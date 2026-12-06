from __future__ import annotations

import base64
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


_RECOGNIZE = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
    $_.GetParameters().Length -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
function Await($operation, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    return $task.GetAwaiter().GetResult()
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:MLA_OCR_INPUT)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    try {
        $engine = $null
        foreach ($tag in @('en-US', 'ru-RU')) {
            $language = [Windows.Globalization.Language]::new($tag)
            if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($language)) {
                $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
                break
            }
        }
        if ($null -eq $engine) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
        }
        if ($null -eq $engine) { '{"words":null}'; exit }
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $words = @(foreach ($line in $result.Lines) {
            foreach ($word in $line.Words) {
                $r = $word.BoundingRect
                @{ text = $word.Text; x = $r.X; y = $r.Y; w = $r.Width; h = $r.Height }
            }
        })
        ConvertTo-Json -Compress -Depth 3 -InputObject @{ words = $words; angle = $result.TextAngle }
    } finally { $bitmap.Dispose() }
} finally { $stream.Dispose() }
"""


@dataclass(frozen=True)
class OcrText:
    words: list[dict]
    angle: float


def recognize_text(path: Path) -> OcrText:
    if os.name != "nt":
        raise RuntimeError("Распознавание фотографий доступно в Windows.")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = base64.b64encode(_RECOGNIZE.encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
            env={**os.environ, "MLA_OCR_INPUT": str(path.resolve())},
            stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
            encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Windows не успела распознать текст на фото.") from exc
    if result.returncode:
        detail = result.stderr.splitlines()
        raise RuntimeError("Не удалось запустить распознавание Windows."
                           + (f"\n{detail[0]}" if detail else ""))
    payload = json.loads(result.stdout)
    if payload["words"] is None:
        raise RuntimeError("Установите компонент распознавания текста для английского "
                           "или русского языка в параметрах языка Windows.")
    return OcrText(payload["words"], float(payload.get("angle") or 0.0))
