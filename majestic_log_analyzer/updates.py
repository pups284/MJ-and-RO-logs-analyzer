from __future__ import annotations

import re
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest


VERSION_URL = "https://raw.githubusercontent.com/pups284/MJ-and-RO-logs-analyzer/main/version.txt"
RELEASE_URL = "https://github.com/pups284/MJ-and-RO-logs-analyzer/releases/latest"
CHECK_INTERVAL = 24 * 60 * 60


def version_parts(value: str) -> tuple[int, ...]:
    value = value.strip()
    if not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", value):
        raise ValueError("Ожидается номер версии в формате X.Y.Z.")
    return tuple(int(part) for part in value.split("."))


def local_version() -> str:
    directory = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    try:
        value = (directory / "version.txt").read_text(encoding="utf-8-sig").strip()
        version_parts(value)
    except (OSError, ValueError):
        return ""
    return value


def is_newer(remote: str, installed: str) -> bool:
    try:
        return version_parts(remote) > version_parts(installed)
    except (AttributeError, ValueError):
        return False


class UpdateCheck(QObject):
    finished = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.network = QNetworkAccessManager(self)

    def start(self):
        request = QNetworkRequest(QUrl(VERSION_URL))
        request.setHeader(QNetworkRequest.UserAgentHeader, "MajesticLogAnalyzer")
        request.setTransferTimeout(10000)
        reply = self.network.get(request)
        reply.finished.connect(lambda: self._finish(reply))

    def _finish(self, reply):
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                self.finished.emit("", reply.errorString())
                return
            data = bytes(reply.read(128))
            if not reply.atEnd():
                raise ValueError("Слишком длинный файл версии.")
            version = data.decode("utf-8-sig").strip()
            version_parts(version)
            self.finished.emit(version, "")
        except ValueError as exc:
            self.finished.emit("", str(exc))
        finally:
            reply.deleteLater()
