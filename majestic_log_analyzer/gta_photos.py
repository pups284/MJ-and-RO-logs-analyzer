from __future__ import annotations

import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from statistics import median


ROOT_FILES = set("""
    battleye redistributables update x64 bink2w64.dll common.rpf
    d3dcompiler_46.dll d3dcsx_46.dll fvad.dll gfsdk_shadowlib.win64.dll
    gfsdk_txaa.win64.dll gfsdk_txaa_alpharesolve.win64.dll gpuperfapidx11-x64.dll
    gta5 gta5_be gtavlanguageselect gtavlauncher installscript.vdf installscript_sdk.vdf
    libcurl.dll libtox.dll nvpmapi.core.win64.dll opus.dll opusenc.dll playgtav
    steam_api64.dll .egstore eossdk-win64-shipping.dll redistributableuninstaller title.rgl version versioninfo
    xcurl.dll zlib1.dll
""".split()) | {f"x64{letter}.rpf" for letter in "abcdefghijklmnopqrstuvw"}
UPDATE_FILES = {"update.rpf", "update2.rpf"}
UPDATE_ENTRIES = UPDATE_FILES | {"x64"}
KNOWN = ROOT_FILES | UPDATE_FILES
EXPECTED_KB = {"common.rpf": 27056, "update.rpf": 1966986, "update2.rpf": 491936}
_EXECUTABLES = {"gta5", "gta5_be", "gtavlanguageselect", "gtavlauncher", "playgtav",
                "redistributableuninstaller"}
_ARCHIVE_NAME = re.compile(r"x64[a-w]\.rpf$")
_HEADERS = {"имя", "name", "название", "файл", "item", "размер", "size", "тип", "type",
            "датаизменения", "datemodified"}
_HIDDEN_EXTENSIONS = {name.rsplit(".", 1)[0]: name for name in KNOWN if name.rfind(".") > 0}
_EPIC_SDK = re.compile(r"eossdk-win64-shipping-\d+(?:[.,]+\d+){1,3}(?:\.dll)?$")
_SIZE = re.compile(r"([0-9]+(?:[ ,.][0-9]{3})*)\s*(?:[kк][bбs56в]|ki[bб])", re.I)
_SIZE_WITH_CLIPPED_UNIT = re.compile(r"(\d+(?:[ ,.][0-9]{3})*)\s*[kк]?", re.I)
_SIZE_UNIT = re.compile(r"(?:[kк][bбs56в]|ki[bб])$", re.I)
_DATE = re.compile(r"^\d{1,2}[./-]?\d{2}[./-]?(?:19|20)\d{2}$")
_DATE_CANDIDATE = re.compile(r"^\d{1,2}[./-]?\d{2}[./-]?\d{4}$")
_DATE_HEADERS = {"дата", "date", "aaта", "aaтa", "aata", "aara", "nata", "датаизменения"}
_SIZE_HEADERS = {"размер", "size", "pa3mep", "paзmep", "pasuep", "puuep"}
_TYPE_HEADERS = {"тип", "type", "tnn", "tun", "tyn", "tnp"}
_ICON_READINGS = {"—", "–", "•", "o", "0", "b", "d", "i", "l", "u"}
_HOMOGLYPHS = str.maketrans("авсекмортхуАВСЕКМОРТХУ", "abcekmoptxyABCEKMOPTXY")
_OCR_ALIASES = {
    "gpuperfapldx11-x64.dll": "gpuperfapidx11-x64.dll",
    "iibcurl.dll": "libcurl.dll",
    "ibtox.dll": "libtox.dll",
    "xcur1.dll": "xcurl.dll",
    "zlibl.dll": "zlib1.dll",
    "zhbl.dll": "zlib1.dll",
}
_OCR_ALIASES |= {name.removesuffix(".dll"): target for name, target in _OCR_ALIASES.items()}
_OCR_ALIASES.update({"reshade.iog": "reshade.log", "reshade.1og": "reshade.log"})


@dataclass(frozen=True)
class Word:
    text: str
    x: float
    y: float
    w: float
    h: float

    @property
    def center(self) -> float:
        return self.y + self.h / 2


@dataclass(frozen=True)
class PhotoRow:
    name: str
    key: str
    rect: tuple[float, float, float, float]
    size_kb: int | None
    doubtful: bool = False
    confirmed: bool = False
    readings: tuple[str, ...] = ()
    manual: bool = False


@dataclass(frozen=True)
class Finding:
    row: PhotoRow
    reason: str
    mark: bool = True
    suggested_name: str = ""


def _key(text: str) -> str:
    key = re.sub(r"\s+", "", text.translate(_HOMOGLYPHS).lower())
    key = re.sub(r"[,·](?=[a-z0-9]+$)", ".", key)
    key = re.sub(r"\.d[il1]{2}$", ".dll", key)
    key = re.sub(r"^(gfsdk)(txaa|shadowlib)", r"\1_\2", key)
    key = re.sub(r"^(gfsdk_(?:txaa(?:_alpharesolve)?|shadowlib))win64\b", r"\1.win64", key)
    key = re.sub(r"^(d3dcsx|d3dcompiler)(46)(?=\.|$)", r"\1_\2", key)
    if key in {"gta5be", "gta5-be"}:
        return "gta5_be"
    if _EPIC_SDK.fullmatch(key):
        return "eossdk-win64-shipping.dll"
    archive = re.fullmatch(r"[x18*]64([a-w01])(?:[.,'’]*r(?:p[f;(!]?|f{1,2})?)?", key)
    if archive:
        letter = {"0": "o", "1": "l"}.get(archive[1], archive[1])
        return f"x64{letter}.rpf"
    if key.endswith(".exe") and key[:-4] in _EXECUTABLES:
        key = key[:-4]
    if key in {"version.txt", "versioninfo.txt"}:
        key = key[:-4]
    key = key.rstrip(".")
    if key not in KNOWN:
        key = _HIDDEN_EXTENSIONS.get(key, key)
    return _OCR_ALIASES.get(key, key)


def correct_row_name(row: PhotoRow, name: str) -> PhotoRow:
    key = name.casefold()
    if key.endswith(".exe") and key[:-4] in _EXECUTABLES:
        key = key[:-4]
    elif key in {"version.txt", "versioninfo.txt"}:
        key = key[:-4]
    elif _EPIC_SDK.fullmatch(key):
        key = "eossdk-win64-shipping.dll"
    elif key not in KNOWN:
        key = _HIDDEN_EXTENSIONS.get(key, key)
    return replace(row, name=name, key=key, doubtful=False, confirmed=True, manual=True)


def _row_line(words: list[Word], height: float) -> list[list[Word]]:
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda w: w.center):
        if lines and word.center - lines[-1][0].center <= height * .60:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda w: w.x) for line in lines]


def _name_words(words: list[Word], height: float) -> list[Word]:
    name = words[:1]
    for word in words[1:]:
        gap = word.x - (name[-1].x + name[-1].w)
        if _DATE.match(word.text) or gap > height * 1.65:
            break
        name.append(word)
    return name


def _read_size_cell(words: list[Word], *, clipped_unit: bool = False) -> int | None:
    if not words:
        return None
    start = len(words) - 1
    while start > 0:
        left, right = words[start - 1:start + 1]
        gap = right.x - left.x - left.w
        # A timestamp or a missing group of digits leaves a gap wider than ordinary number spacing.
        if gap > max(4, min(left.h, right.h) * 1.15) or not re.fullmatch(r"[\d,.]+", left.text):
            break
        start -= 1
    text = " ".join(word.text for word in words[start:])
    match = _SIZE.fullmatch(text)
    if match is None and clipped_unit:
        match = _SIZE_WITH_CLIPPED_UNIT.fullmatch(text)
    return int(re.sub(r"\D", "", match[1])) if match else None


def read_rows(raw_words: list[dict], sx: float = 1, sy: float = 1,
              offset: int = 0, top: int = 0) -> list[PhotoRow]:
    words = [Word(w["text"], w["x"] / sx + offset, w["y"] / sy + top, w["w"] / sx, w["h"] / sy)
             for w in raw_words if w["text"].strip() and w["h"]]
    if not words:
        return []
    height = median(w.h for w in words)
    lines = _row_line(words, height)
    # Recognized GTA names identify the Explorer name column even if OCR reads icons as text.
    anchors = []
    for line in lines:
        for i, word in enumerate(line):
            name = _name_words(line[i:], height)
            if _key(" ".join(w.text for w in name)) in KNOWN:
                anchors.append(word.x)

    if not anchors:
        anchors = [line[0].x for line in lines if line]
    tolerance = max(3, height * .75)
    x = max(anchors, key=lambda a: sum(abs(a - other) <= tolerance for other in anchors))
    tolerance = max(tolerance, height * 1.15)
    rows = []
    for line in lines:
        aligned = [i for i, w in enumerate(line) if abs(w.x - x) <= tolerance]
        if not aligned:
            continue
        tail = line[aligned[0]:]
        name_words = _name_words(tail, height)
        if (len(name_words) > 1 and name_words[0].text.casefold() in _ICON_READINGS
                and (name_words[0].text in {"—", "–", "•"}
                     or _key(" ".join(w.text for w in name_words[1:])) in KNOWN)):
            name_words = name_words[1:]
            tail = tail[1:]
        name = " ".join(w.text for w in name_words)
        metadata = " ".join(w.text for w in tail[len(name_words):])
        key = _key(name)
        if key == "update" and re.search(r"rpf", metadata, re.I):
            key = "update.rpf"
        header = re.sub(r"\s+", "", name.lower())
        if header in _HEADERS or key in _HEADERS or not any(c.isalpha() for c in key):
            continue
        if any(c in name for c in "\\/:<>?\"|"):
            continue
        size_kb = _read_size_cell(tail[len(name_words):])
        expected = EXPECTED_KB.get(key)
        if expected is not None and size_kb != expected and str(expected).startswith(str(size_kb)):
            size_kb = None
        left, top = name_words[0].x, min(w.y for w in name_words)
        right = max(w.x + w.w for w in name_words)
        bottom = max(w.y + w.h for w in name_words)
        rows.append(PhotoRow(name, key, (left, top, right - left, bottom - top), size_kb,
                             "…" in name or "..." in name))
    return rows


def explorer_table_crop(scans: list[tuple[list[dict], float, float]],
                        width: int, height: int) -> tuple[int, int, int, int, float] | None:
    for words, sx, sy in scans:
        for date in (w for w in words if w["text"].casefold() in _DATE_HEADERS):
            titles = [w for w in words if w["text"].casefold() in _TYPE_HEADERS
                      and date["x"] < w["x"] and abs(w["y"] - date["y"]) <= date["h"] * 1.2]
            if not titles:
                continue
            title = min(titles, key=lambda w: w["x"])
            gap = (title["x"] - date["x"]) / sx
            glyph = date["h"] / sy
            if not 3 * glyph <= gap <= width / 3:
                continue
            left = max(0, round(date["x"] / sx - 1.9 * gap))
            right = min(width, round(title["x"] / sx + 1.45 * gap))
            top = max(0, round(date["y"] / sy - 1.4 * glyph))
            values = [w["y"] / sy for w in words
                      if title["x"] < w["x"] < right * sx and w["y"] > title["y"]
                      and (re.search(r"rpf", w["text"], re.I) or re.match(r"\d", w["text"]))]
            bottom = min(height, round(max(values, default=top + 18 * glyph) + 2.5 * glyph))
            if bottom > top + 3 * glyph:
                return left, top, right - left, bottom - top, date["y"] / sy + glyph
    return None


def identify_hidden_update(rows: list[PhotoRow]) -> list[PhotoRow]:
    keys = {row.key for row in rows}
    if {"update", "update2.rpf"} <= keys and not keys & (ROOT_FILES - {"update", "x64"}):
        return [replace(row, key="update.rpf") if row.key == "update" else row for row in rows]
    return rows


def remove_icon_duplicates(rows: list[PhotoRow]) -> list[PhotoRow]:
    anchors = [row for row in rows if row.key in KNOWN]
    result = []
    for row in rows:
        words = row.name.casefold().split()
        icon = bool(words and (words[0] in _ICON_READINGS or re.match(r"^[o0]164[a-w]$", words[0])))
        if icon and row.key not in KNOWN:
            x, y, w, h = row.rect
            if any(x < ax <= x + w + h and abs(y + h / 2 - ay - ah / 2) <= max(h, ah) * .75
                   for ax, ay, _, ah in (anchor.rect for anchor in anchors)):
                continue
        result.append(row)
    return result


def confirm_names(rows: list[PhotoRow], scans: list[tuple[list[dict], float, float]]) -> list[PhotoRow]:
    result = []
    for row in rows:
        if row.confirmed or row.key in KNOWN or len(row.key) < 3 or " " in row.name:
            result.append(row)
            continue
        x, y, _, h = row.rect
        matches = sum(any(abs(w["x"] / sx - x) <= h
                          and abs((w["y"] + w["h"] / 2) / sy - y - h / 2) <= h * .75
                          and _key(w["text"]) == row.key for w in words)
                      for words, sx, sy in scans)
        result.append(replace(row, confirmed=True, doubtful=False) if matches >= 2 else row)
    return result


def name_crop(rows: list[PhotoRow], scans: list[tuple[list[dict], float, float]],
              image_width: int) -> tuple[int, int] | None:
    anchors = [row for row in rows if row.key in KNOWN]
    if not anchors:
        return None
    x = median(row.rect[0] for row in anchors)
    height = median(row.rect[3] for row in anchors)
    left = max(0, int(min(row.rect[0] for row in anchors) - height * .5))
    for pattern in (_DATE, _DATE_CANDIDATE):
        for words, sx, _ in scans:
            dates = [w["x"] / sx for w in words if pattern.fullmatch(w["text"]) and w["x"] / sx > x + 5 * height]
            if len(dates) >= 2:
                return left, int(median(dates) - 2)
    # The filenames can be readable even when the date column is blurred or outside the photo.
    right = max(row.rect[0] + row.rect[2] for row in anchors) + 8 * height
    return left, min(image_width, round(right))


def keep_name_column(rows: list[PhotoRow], scans: list[tuple[list[dict], float, float]],
                     name_end: int | None, table_top: float | None = None) -> list[PhotoRow]:
    anchors = [row for row in rows if row.key in KNOWN]
    if not anchors:
        return rows
    height = median(row.rect[3] for row in anchors)
    left = min(row.rect[0] for row in anchors) - height * 1.5
    right = max(row.rect[0] for row in anchors) + height * 1.5
    top = min(row.rect[1] for row in anchors)
    header_bottom = table_top
    if name_end is not None:
        dates = [w["y"] / sy for words, sx, sy in scans for w in words
                 if abs(w["x"] / sx - name_end) <= 3 * height and _DATE.fullmatch(w["text"])]
        if dates:
            top = min(top, min(dates))
            first_date = min(dates)
            # Two aligned column titles distinguish the table header from Explorer's toolbar.
            for words, sx, sy in scans:
                date_titles = [w for w in words if abs(w["x"] / sx - name_end) <= 3 * height
                               and w["text"].casefold() in _DATE_HEADERS]
                for title in date_titles:
                    bottom = (title["y"] + title["h"]) / sy
                    if bottom >= first_date:
                        continue
                    if any(w["x"] > title["x"] and w["text"].casefold() in _SIZE_HEADERS
                           and abs(w["y"] - title["y"]) <= height * sy for w in words):
                        header_bottom = max(header_bottom or 0, bottom)
    if header_bottom is not None:
        return [row for row in rows if left <= row.rect[0] <= right and row.rect[1] > header_bottom]
    return [row for row in rows if left <= row.rect[0] <= right
            and (row.rect[1] >= top - height or row.key in KNOWN)]


def explorer_row_centers(rows: list[PhotoRow]) -> tuple[list[tuple[float, float]], float] | None:
    if len(rows) < 6:
        return None
    height = median(row.rect[3] for row in rows)
    points = [(x, y + h / 2) for x, y, _, h in (row.rect for row in rows)]
    gaps = [b[1] - a[1] for a, b in zip(points, points[1:])]
    steps = [gap for gap in gaps if 1.4 * height <= gap <= 3.8 * height]
    if len(steps) < len(gaps) * .6:
        return None
    pitch = median(steps)
    if sum(abs(gap - pitch) <= .22 * pitch for gap in steps) < len(steps) * .75:
        return None
    centers = [points[0]]
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        distance = (y2 - y1) / pitch
        count = round(distance)
        if 2 <= count <= 4 and abs(count - distance) <= .3:
            centers.extend((x1 + (x2 - x1) * i / count, y1 + (y2 - y1) * i / count)
                           for i in range(1, count))
        centers.append((x2, y2))
    return centers, pitch


def recover_sizes(rows: list[PhotoRow], scans: list[tuple[list[dict], float, float]],
                  name_end: int) -> list[PhotoRow]:
    result = []
    for row in rows:
        expected = EXPECTED_KB.get(row.key)
        if expected is not None and row.size_kb is None:
            _, y, _, h = row.rect
            votes: dict[int, int] = {}
            # On photos of monitors, the size may sit slightly above or below the filename.
            for words, sx, sy in scans:
                tail = sorted((Word(w["text"], w["x"] / sx, w["y"] / sy, w["w"] / sx, w["h"] / sy)
                               for w in words if w["x"] / sx > name_end + 6 * h
                               and abs((w["y"] + w["h"] / 2) / sy - y - h / 2) <= 1.25 * h),
                              key=lambda w: w.x)
                value = _read_size_cell(tail, clipped_unit=True)
                if value is not None:
                    if value != expected and str(expected).startswith(str(value)):
                        continue
                    votes[value] = votes.get(value, 0) + 1
            if expected in votes:
                row = replace(row, size_kb=expected)
            elif len(votes) == 1 and next(iter(votes.values())) >= 2:
                row = replace(row, size_kb=next(iter(votes)))
        result.append(row)
    return result


def size_crop(rows: list[PhotoRow], scans: list[tuple[list[dict], float, float]],
              name_end: int, width: int, height: int) -> tuple[int, int, int, int] | None:
    missing = [row for row in rows if row.key in EXPECTED_KB and row.size_kb is None]
    if not missing:
        return None
    glyph = median(row.rect[3] for row in missing)
    top = max(0, round(min(row.rect[1] for row in missing) - glyph))
    bottom = min(height, round(max(row.rect[1] + row.rect[3] for row in missing) + glyph))
    units = [(w["x"] + w["w"]) / sx for words, sx, sy in scans for w in words
             if w["x"] / sx > name_end + 6 * glyph and top <= w["y"] / sy <= bottom
             and _SIZE_UNIT.search(w["text"])]
    if not units:
        return None
    end = median(units)
    left = max(0, round(end - 8 * glyph))
    right = min(width, round(end + 1.5 * glyph))
    return (left, top, right - left, bottom - top) if right > left and bottom > top else None


def merge_rows(primary: list[PhotoRow], secondary: list[PhotoRow]) -> list[PhotoRow]:
    merged = list(primary)
    for row in secondary:
        x, y, _, h = row.rect
        matches = []
        for index, other in enumerate(merged):
            ox, oy, _, oh = other.rect
            height = max(h, oh)
            distance = abs(y + h / 2 - oy - oh / 2)
            if distance <= max(3, height * .7) and abs(x - ox) <= max(4, height):
                matches.append((distance, index, other))
        if not matches:
            merged.append(row)
            continue
        _, index, other = min(matches, key=lambda match: match[0])
        best = other
        exact_name = row.name.casefold() == row.key
        specific_archive = other.key == "x64" and _ARCHIVE_NAME.fullmatch(row.key)
        if (row.key == other.key and exact_name) or (
            row.key in KNOWN and (other.key not in KNOWN or specific_archive)
        ):
            best = row
        sizes = {r.size_kb for r in (row, other) if r.key == best.key and r.size_kb is not None}
        expected = EXPECTED_KB.get(best.key)
        size = expected if expected in sizes else sizes.pop() if len(sizes) == 1 else None
        confirmed = row.key == other.key or best.confirmed
        merged[index] = PhotoRow(
            best.name, best.key, best.rect, size,
            ("…" in best.name or "..." in best.name)
            or (best.key not in KNOWN and not confirmed), confirmed,
            tuple(dict.fromkeys((other.readings or (other.name,)) + (row.readings or (row.name,)))),
        )
    return sorted(merged, key=lambda row: row.rect[1])


def repair_names(rows: list[PhotoRow]) -> list[PhotoRow]:
    def compact(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", _key(name).removesuffix(".dll"))

    variants = [(key, compact(key)) for key in ROOT_FILES]
    result = []
    for row in rows:
        if row.key in KNOWN or row.confirmed:
            result.append(row)
            continue
        readings = {compact(name) for name in row.readings}
        readings = {name for name in readings if len(name) >= 11}
        matches = []
        if len(readings) >= 2:
            for key, name in variants:
                scores = sorted((SequenceMatcher(None, read, name).ratio() for read in readings), reverse=True)
                if scores[0] >= .88 and scores[1] >= .85:
                    matches.append(key)
        if len(matches) == 1:
            result.append(replace(row, name=matches[0], key=matches[0], doubtful=False))
        else:
            result.append(row)
    return result


def detect_folder(rows: list[PhotoRow]) -> str | None:
    names = {row.key for row in rows}
    root = (names & ROOT_FILES) - {"x64"}
    if UPDATE_FILES <= names:
        return "update"
    if len(root) >= 2 or root & {"common.rpf", "gta5", ".egstore"}:
        return "root"
    if names & UPDATE_FILES:
        return "update"
    return None


def check_rows(rows: list[PhotoRow], folder: str) -> list[Finding]:
    expected = UPDATE_ENTRIES if folder == "update" else ROOT_FILES
    findings = []
    for index, row in enumerate(rows):
        if row.key not in expected:
            if row.manual:
                findings.append(Finding(row, "Лишний файл или папка"))
                continue
            # Small OCR errors in stock names shouldn't be sent as instructions to delete them.
            damaged_archive = (len(row.key) <= 10
                               and re.match(r"[x18*]64.*(?:\.r|rpa?p?f)", row.key)
                               and not re.fullmatch(r"x64[a-z]\.rpf", row.key))
            damaged_launcher = re.match(r"^gta5[ _]*[a-z]{1,2}$", row.name.strip(), re.I)
            if (folder == "root" and row.key == "gta5rf" and index > 0
                    and rows[index - 1].key == "gta5" and row.name.casefold() == "gta5 rf"):
                findings.append(Finding(row, "Возможно GTA5_BE · окончание имени неразборчиво",
                                        False, "GTA5_BE"))
            elif row.doubtful or not row.confirmed or damaged_archive or damaged_launcher:
                findings.append(Finding(row, "Проверьте имя на фото", False))
            else:
                findings.append(Finding(row, "Лишний файл или папка"))
        elif row.key in EXPECTED_KB:
            expected_kb = f"{EXPECTED_KB[row.key]:,}".replace(",", " ")
            if row.size_kb is None:
                findings.append(Finding(row, f"Размер не прочитан · ожидается {expected_kb} КБ", False))
            elif row.size_kb != EXPECTED_KB[row.key]:
                actual = f"{row.size_kb:,}".replace(",", " ")
                findings.append(Finding(row, f"{actual} КБ · ожидается {expected_kb} КБ"))
    return findings
