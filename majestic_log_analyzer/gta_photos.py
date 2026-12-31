from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from math import floor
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
ROCKSTAR_ROOT_FILES = {"index.bin", "uninstall.exe"}
KNOWN = ROOT_FILES | UPDATE_FILES | ROCKSTAR_ROOT_FILES
EXPECTED_KB = {"common.rpf": 27056, "update.rpf": 1966986, "update2.rpf": 491936}
_EXECUTABLES = {"gta5", "gta5_be", "gtavlanguageselect", "gtavlauncher", "playgtav",
                "redistributableuninstaller"}
_ARCHIVE_NAME = re.compile(r"x64[a-w]\.rpf$")
_HEADERS = {"имя", "ім'я", "ім’я", "name", "название", "файл", "item", "размер", "розмір", "size", "тип", "type",
            "датаизменения", "datemodified"}
_HIDDEN_EXTENSIONS = {name.rsplit(".", 1)[0]: name for name in KNOWN if name.rfind(".") > 0}
_EPIC_SDK = re.compile(r"eossdk-win64-shipping-\d+(?:[.,]+\d+){1,3}(?:\.dll)?$")
# OCR can join some digit groups while keeping the spaces between others.
_SIZE_NUMBER = r"([0-9]+(?:[ ,.](?:[0-9]{3})+)*)"
_SIZE_UNIT_PATTERN = r"(?:[kк][bбs56вeе]|ki[bб])"
_SIZE = re.compile(rf"{_SIZE_NUMBER}\s*{_SIZE_UNIT_PATTERN}", re.I)
_SIZE_WITH_CLIPPED_UNIT = re.compile(rf"{_SIZE_NUMBER}\s*[kк]?", re.I)
_SIZE_UNIT = re.compile(_SIZE_UNIT_PATTERN, re.I)
_DATE = re.compile(r"^\d{1,2}[./-]?\d{2}[./-]?(?:19|20)\d{2}$")
_DATE_CANDIDATE = re.compile(r"^\d{1,2}[./-]?\d{2}[./-]?\d{4}$")
_DATE_HEADERS = {"дата", "date", "aaта", "aaтa", "aata", "aara", "nata", "датаизменения"}
_SIZE_HEADERS = {"размер", "розмір", "size", "pa3mep", "paзmep", "pasuep", "puuep", "p03mip"}
_TYPE_HEADERS = {"тип", "type", "tnn", "tun", "tyn", "tnp", "thn"}
_EXTRA_TYPE = re.compile(
    r'["“«]\s*(?:asi|png|jpe?g|bmp|webp|gif)\s*["”»]'
    r'|\b(?:asi|png|jpe?g|bmp|webp|gif)\s+(?:file|image)\b'
    r'|\bфайл\s+(?:asi|png|jpe?g|bmp|webp|gif)\b', re.I
)
_RESHADE_LOG = re.compile(r"r?esh[a&•.]de\.?[il1j][o0][g9]([0-9]*)$")
_RESHADE_KEY = re.compile(r"reshade\.log[0-9]*$")
_RESHADE_LOG_TYPE = re.compile(r'\blog([0-9ia]*)\b', re.I)
_ASI_TYPE = re.compile(r'\basi\b', re.I)
_EXTRA_ENTRIES = {
    "mods", "dxgi.dll", "d3dcompiler_46e.dll", "launcher.exe", "rockstarsteamhelper.exe",
    "rockstarxboxhelper.dll", "ucrtbase.dll", "uninstall.exe",
    "enbseries", "shaderinput", "enbseries.ini", "enblocal.ini",
    "openiv.asi", "opencamerav.asi", "dinput8.dll",
}
_API_SET_DLL = re.compile(r"api-ms-win-(?:core|crt)-[a-z][a-z0-9-]*(?:\.dll)?$")
_TILE_DETAIL = re.compile(r'["“«]?(?:rpf|vdf|asi|rgl)["”»]?|\d+(?:\.\d+){2,3}', re.I)
_ICON_READINGS = {"—", "–", "•", "o", "0", "b", "d", "i", "l", "u"}
_HOMOGLYPHS = str.maketrans("авсекмортхуАВСЕКМОРТХУ", "abcekmoptxyABCEKMOPTXY")
_OCR_ALIASES = {
    "8attieye": "battleye",
    "battfeye": "battleye",
    "gta58e.exe": "gta5_be",
    "gpuperfapldx11-x64.dll": "gpuperfapidx11-x64.dll",
    "iibcurl.dll": "libcurl.dll",
    "ibtox.dll": "libtox.dll",
    "xcur1.dll": "xcurl.dll",
    "zlibl.dll": "zlib1.dll",
    "zhbl.dll": "zlib1.dll",
}
_OCR_ALIASES |= {name.removesuffix(".dll"): target for name, target in _OCR_ALIASES.items()}
_OCR_ALIASES.update({"reshade.iog": "reshade.log", "reshade.1og": "reshade.log"})
_OCR_ALIASES.update({
    "enbsete": "enbseries", "shadennput": "shaderinput",
    "enbseies.ini": "enbseries.ini", "enbseiz.ini": "enbseries.ini",
    "enblocal.•n•": "enblocal.ini", "opencamerav•si": "opencamerav.asi",
    "redistributable": "redistributables",
    "titie.rgl": "title.rgl",
    "d.nput&dll": "dinput8.dll", "dunput&dll": "dinput8.dll",
})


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
class ExplorerTable:
    name_start: float
    date_start: float
    type_start: float
    size_start: float
    size_end: float
    header_bottom: float
    glyph: float
    slope: float = 0

    def row_y(self, x: float, y: float) -> float:
        return y - (x - self.name_start) * self.slope

    def contains_name(self, x: float, y: float) -> bool:
        return (self.name_start - .85 * self.glyph <= x < self.date_start
                and self.row_y(x, y) > self.header_bottom)


@dataclass(frozen=True)
class ExplorerTileGrid:
    origin: float
    pitch: float
    glyph: float

    def slot(self, y: float) -> int:
        return floor((y - self.origin + .93 * self.glyph) / self.pitch)

    def offset(self, y: float) -> float:
        return y - self.origin - self.slot(y) * self.pitch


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
    extra_type: bool = False
    size_conflicts: tuple[int, ...] = ()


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
    key = re.sub(r"^api-rns-win-(?=core-|crt-)", "api-ms-win-", key)
    key = re.sub(r"^(gfsdk)(txaa|shadowlib)", r"\1_\2", key)
    key = re.sub(r"^gfsdk_txaa_?alphares[o0][li1]ve(?=\.?win64\b)", "gfsdk_txaa_alpharesolve", key)
    key = re.sub(r"^(gfsdk_(?:txaa(?:_alpharesolve)?|shadowlib))win64\b", r"\1.win64", key)
    key = re.sub(r"^(d3dcsx|d3dcompiler)(46)(?=\.|$)", r"\1_\2", key)
    if key in {"gta5be", "gta5-be"}:
        return "gta5_be"
    reshade_log = _RESHADE_LOG.fullmatch(key)
    if reshade_log:
        return f"reshade.log{reshade_log[1]}"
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


def _is_extra_entry(key: str) -> bool:
    return key in _EXTRA_ENTRIES or bool(_RESHADE_KEY.fullmatch(key) or _API_SET_DLL.fullmatch(key))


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
    text = " ".join(" ".join(word.text for word in words[start:]).split())
    match = _SIZE.fullmatch(text)
    if match is None and clipped_unit:
        match = _SIZE_WITH_CLIPPED_UNIT.fullmatch(text)
    return int(re.sub(r"\D", "", match[1])) if match else None


def _scan_words(raw_words: list[dict], sx: float, sy: float,
                offset: int = 0, top: int = 0) -> list[Word]:
    return [Word(w["text"], w["x"] / sx + offset, w["y"] / sy + top, w["w"] / sx, w["h"] / sy)
            for w in raw_words if w["text"].strip() and w["h"]]


def _photo_row(name_words: list[Word], type_words: list[Word], size_words: list[Word]) -> PhotoRow | None:
    name = " ".join(w.text for w in name_words)
    metadata = " ".join(w.text for w in type_words)
    key = _key(name)
    if not re.fullmatch(r"reshade\.log[0-9]+", key) and re.fullmatch(r"r?eshade(?:\.?[il1]og[0-9ilaog]*)?", key):
        log_type = _RESHADE_LOG_TYPE.search(metadata)
        if log_type:
            number = log_type[1].lower().translate(str.maketrans("ia", "14"))
            key = f"reshade.log{number}"
    # Windows OCR sometimes joins the last two letters of .txt into an 'n'.
    if key in {"version.tn", "versioninfo.tn"} and re.search(r"\btxt\b", metadata, re.I):
        key = key.removesuffix(".tn")
    if key.endswith(".asl") and _ASI_TYPE.search(metadata):
        key = key.removesuffix(".asl") + ".asi"
    if re.search(r"\brpf\b", metadata, re.I):
        if key == "update":
            key = "update.rpf"
        elif re.fullmatch(r"(?:common|update2?)[.-]rp[ft]", key):
            key = key[:-4] + ".rpf"
    header = re.sub(r"\s+", "", name.lower())
    if header in _HEADERS or key in _HEADERS or not any(c.isalpha() for c in key):
        return None
    if any(c in name for c in '\\/:<>?"|'):
        return None
    size_kb = _read_size_cell(size_words)
    left, top = name_words[0].x, min(w.y for w in name_words)
    right = max(w.x + w.w for w in name_words)
    bottom = max(w.y + w.h for w in name_words)
    display_name = key if key in _EXTRA_ENTRIES and name.casefold() != key else name
    return PhotoRow(display_name, key, (left, top, right - left, bottom - top), size_kb,
                    "…" in name or "..." in name, extra_type=bool(_EXTRA_TYPE.search(metadata)))


def _table_rows(words: list[Word], table: ExplorerTable) -> list[PhotoRow]:
    names = [w for w in words if table.contains_name(w.x, w.y)]
    lines = _row_line(names, table.glyph)
    lines = [line for line in lines if line[0].x <= table.name_start + 1.4 * table.glyph]
    if not lines:
        return []
    lines.sort(key=lambda line: table.row_y(line[0].x, line[0].center))
    centers = [table.row_y(line[0].x, line[0].center) for line in lines]
    # A date can locate a row even when OCR misses its filename. Reserve that row's cells.
    date_centers = [table.row_y(w.x, w.center) for w in words
                    if table.date_start <= w.x < table.date_start + 2 * table.glyph
                    and _DATE_CANDIDATE.fullmatch(w.text)]
    slots = sorted([(y, index) for index, y in enumerate(centers)]
                   + [(y, None) for y in date_centers
                      if all(abs(y - center) > .85 * table.glyph for center in centers)],
                   key=lambda slot: slot[0])
    positions = [y for y, _ in slots]
    cells: list[tuple[list[Word], list[Word]]] = [([], []) for _ in lines]
    for word in sorted(words, key=lambda w: w.x):
        if not table.type_start <= word.x < table.size_end:
            continue
        y = table.row_y(word.x, word.center)
        index = bisect_left(positions, y)
        center, row_index = min(slots[max(0, index - 1):index + 1], key=lambda slot: abs(slot[0] - y))
        if row_index is not None and abs(center - y) <= .85 * table.glyph:
            type_words, size_words = cells[row_index]
            (size_words if word.x >= table.size_start else type_words).append(word)
    return [row for line, (type_words, size_words) in zip(lines, cells)
            if (row := _photo_row(line, type_words, size_words)) is not None]


def read_rows(raw_words: list[dict], sx: float = 1, sy: float = 1,
              offset: int = 0, top: int = 0, *, table: ExplorerTable | None = None) -> list[PhotoRow]:
    words = _scan_words(raw_words, sx, sy, offset, top)
    if not words:
        return []
    if table is not None:
        return _table_rows(words, table)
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
        metadata = tail[len(name_words):]
        row = _photo_row(name_words, metadata, metadata)
        if row is not None:
            rows.append(row)
    return rows


def _column_start(positions: list[float], glyph: float) -> tuple[float, int]:
    if not positions:
        return 0, 0
    cluster = max(([x for x in positions if abs(x - start) <= .85 * glyph] for start in positions),
                  key=len)
    return median(cluster), len(cluster)


def explorer_list_columns(scans: list[tuple[list[dict], float, float]]) -> list[ExplorerTable]:
    words = [word for scan in scans for word in _scan_words(*scan)]
    if not words:
        return []
    glyph = median(word.h for word in words)
    anchors = [word for word in words if _key(word.text) in KNOWN or _is_extra_entry(_key(word.text))]
    columns = []
    while anchors:
        left, _ = _column_start([word.x for word in anchors], glyph)
        near = [word for word in anchors if abs(word.x - left) <= glyph]
        anchors = [word for word in anchors if abs(word.x - left) > glyph]
        if len(_row_line(near, glyph)) >= 3:
            columns.append((left, near))
    columns.sort(key=lambda col: col[0])
    if len(columns) < 2:
        return []
    for (left, first), (right, second) in zip(columns, columns[1:]):
        if right - left < 6 * glyph:
            return []
        aligned = [word for word in first if any(abs(word.center - other.center) <= .65 * glyph for other in second)]
        if len(_row_line(aligned, glyph)) < 2:
            return []
    top = min(word.y for _, entries in columns for word in entries) - glyph
    layouts = []
    for i, (left, _) in enumerate(columns):
        pitch = columns[i + 1][0] - left if i + 1 < len(columns) else left - columns[i - 1][0]
        right = left + pitch - 1.5 * glyph
        layouts.append(ExplorerTable(left, right, right, right, right, top, glyph))
    return layouts


def explorer_tile_grid(scans: list[tuple[list[dict], float, float]],
                       columns: list[ExplorerTable]) -> ExplorerTileGrid | None:
    glyph = columns[0].glyph
    words = [word for scan in scans for word in _scan_words(*scan)]
    anchors = [word for word in words if _key(word.text) in KNOWN or _is_extra_entry(_key(word.text))]
    centers = []
    gaps = []
    details = []
    for column in columns:
        entries = [word for word in anchors if column.contains_name(word.x, word.y)
                   and abs(word.x - column.name_start) <= glyph]
        ys = [median(w.center for w in line) for line in _row_line(entries, glyph)]
        centers.extend(ys)
        gaps.extend(b - a for a, b in zip(ys, ys[1:]) if 3.4 * glyph <= b - a <= 9 * glyph)
        details.append([w.center for w in words if column.contains_name(w.x, w.y)
                        and _TILE_DETAIL.fullmatch(w.text)])
    pitch, votes = _column_start(gaps, glyph)
    if votes < 3:
        return None

    def distance(y: float, start: float) -> float:
        return (y - start + pitch / 2) % pitch - pitch / 2

    start = max(centers, key=lambda y: sum(abs(distance(other, y)) <= .86 * glyph for other in centers))
    offsets = [distance(y, start) for y in centers if abs(distance(y, start)) <= .86 * glyph]
    if len(offsets) < len(centers) * .65:
        return None
    grid = ExplorerTileGrid(start + median(offsets), pitch, glyph)
    # A compact multi-column list can share the same spacing, but has no file details.
    decorated = sum(len({grid.slot(y) for y in ys if 1.15 * glyph <= grid.offset(y) <= pitch - glyph})
                    for ys in details)
    return grid if decorated >= 3 else None


def read_tile_rows(raw_words: list[dict], sx: float, sy: float, *,
                   column: ExplorerTable, grid: ExplorerTileGrid) -> list[PhotoRow]:
    cells: dict[int, list[Word]] = {}
    for word in _scan_words(raw_words, sx, sy):
        if column.contains_name(word.x, word.y):
            cells.setdefault(grid.slot(word.center), []).append(word)
    rows = []
    for _, words in sorted(cells.items()):
        lines = _row_line(words, grid.glyph)
        name = lines[0]
        if (grid.offset(name[0].center) > 1.05 * grid.glyph
                or name[0].x > column.name_start + 1.4 * grid.glyph):
            continue
        details = lines[1:]
        # A long filename itself can wrap onto the next line.
        key = _key(" ".join(w.text for w in name))
        if details and key not in KNOWN:
            continued = name + details[0]
            if _key("".join(w.text for w in continued)) in KNOWN:
                name, details = continued, details[1:]
        metadata = [w for line in details for w in line]
        size = next((line for line in details if _read_size_cell(line) is not None), [])
        row = _photo_row(name, metadata, size)
        if row is not None:
            rows.append(row)
    return rows


def explorer_table(scans: list[tuple[list[dict], float, float]], width: int,
                   rows: list[PhotoRow]) -> ExplorerTable | None:
    fallback = None
    for raw, sx, sy in scans:
        words = _scan_words(raw, sx, sy)
        if not words:
            continue
        glyph = median(w.h for w in words)
        dates = [w for w in words if _DATE_CANDIDATE.fullmatch(w.text)]
        date_x, date_count = _column_start([w.x for w in dates], glyph)
        sizes = [w for w in words if _SIZE_UNIT.fullmatch(w.text) or _SIZE.fullmatch(w.text)]
        headers = [(date, size) for date in words if date.text.casefold() in _DATE_HEADERS
                   for size in words if size.text.casefold() in _SIZE_HEADERS
                   and size.x - date.x >= 8 * glyph and abs(size.center - date.center) <= 1.6 * glyph]
        for date, size in headers:
            header_glyph = max(date.h, size.h)
            table = _fit_explorer_table(words, rows, date.x, size.x, date.y + date.h, header_glyph, width,
                                        sizes, (size.center - date.center) / (size.x - date.x))
            if table is not None:
                return table
        if fallback is None and date_count >= 3:
            units = [w for w in sizes if w.x > date_x + 9 * glyph]
            size_end, unit_count = _column_start([w.x + w.w for w in units], glyph)
            if unit_count >= 2:
                first_date = min(w.y for w in dates if abs(w.x - date_x) <= 1.5 * glyph)
                fallback = _fit_explorer_table(words, rows, date_x, size_end - 9 * glyph,
                                               first_date - 2 * glyph, glyph, width, units)
                if fallback is not None:
                    # The first readable date can be several rows into the list.
                    top = min((y - .6 * fallback.glyph for row in rows
                               for x, y, _, _ in (row.rect,)
                               if abs(x - fallback.name_start) <= fallback.glyph
                               and (row.key in KNOWN or _is_extra_entry(row.key))),
                              default=fallback.header_bottom)
                    fallback = replace(fallback, header_bottom=min(fallback.header_bottom, top))
    return fallback


def _fit_explorer_table(words: list[Word], rows: list[PhotoRow], date_x: float, size_x: float, header_bottom: float,
                        glyph: float, width: int, units: list[Word], slope: float = 0) -> ExplorerTable | None:
    candidates = [w for w in words if w.x < date_x - 2 * glyph and w.y > header_bottom - 2 * glyph]
    starts = [line[i].x for line in _row_line(candidates, glyph) for i in range(len(line))
              if _key(" ".join(w.text for w in _name_words(line[i:], glyph))) in KNOWN]
    name_x, count = _column_start(starts, glyph)
    if count < 2:
        name_x, count = _column_start([x for row in rows if row.key in KNOWN
                                       for x, y, _, _ in (row.rect,)
                                       if x < date_x - 2 * glyph and y > header_bottom], glyph)
    if count < 2:
        return None
    # A centered heading can be slightly higher or lower because of letter shapes.
    slope = slope if abs(slope * (size_x - name_x)) > .45 * glyph else 0
    header_bottom -= (date_x - name_x) * slope
    aligned_types = [w.x for w in words if w.text.casefold() in _TYPE_HEADERS
                     and date_x + 5 * glyph < w.x < size_x - 2 * glyph
                     and abs(w.y - (w.x - name_x) * slope - header_bottom) <= 1.6 * glyph]
    if aligned_types:
        type_x = min(aligned_types)
    else:
        # If OCR misses the heading, look for the stable left edge of the type cells past the timestamp.
        between = [w for w in words if date_x + 8.5 * glyph < w.x < size_x - glyph
                   and w.y - (w.x - name_x) * slope > header_bottom]
        type_x, type_count = _column_start([line[0].x for line in _row_line(between, glyph)], glyph)
        if type_count < 2:
            type_x = min((w.x for w in between if re.fullmatch(r"rpf|txt|asi|log\d*", w.text, re.I)),
                         default=size_x)
    ends = [w.x + w.w for w in units if w.x >= size_x - glyph
            and w.y - (w.x - name_x) * slope > header_bottom]
    size_end = median(ends) + 2.5 * glyph if ends else size_x + 16 * glyph
    return ExplorerTable(name_x, date_x - .65 * glyph, type_x - .65 * glyph,
                         size_x - .65 * glyph, min(width, size_end), header_bottom, glyph, slope)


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
                     name_end: int | None, table_top: float | None = None,
                     *, table: ExplorerTable | None = None) -> list[PhotoRow]:
    if table is not None:
        return [row for row in rows if table.contains_name(*row.rect[:2])
                and row.rect[0] <= table.name_start + 1.4 * table.glyph]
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
            and (row.rect[1] >= top - height or row.key in KNOWN or _is_extra_entry(row.key)
                 or row.extra_type)]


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


def missing_edge_rows(centers: list[tuple[float, float]], pitch: float, table: ExplorerTable,
                      scans: list[tuple[list[dict], float, float]]) -> list[tuple[float, float]]:
    """Look for dates on the same grid just beyond the first and last readable names."""
    dates = [table.row_y(w.x, w.center) for scan in scans for w in _scan_words(*scan)
             if table.date_start <= w.x < table.date_start + 2 * table.glyph
             and _DATE_CANDIDATE.fullmatch(w.text)]
    extra = []
    for (x, y), step in ((centers[0], -pitch), (centers[-1], pitch)):
        for i in range(1, 4):
            expected = y + step * i
            nearby = [d for d in dates if abs(d - expected) < .25 * pitch and d > table.header_bottom]
            if not nearby:
                break
            extra.append((x, median(nearby)))
    return extra


def _size_values(row: PhotoRow) -> set[int]:
    return {row.size_kb} if row.size_kb is not None else set(row.size_conflicts)


def _with_sizes(row: PhotoRow, values: set[int]) -> PhotoRow:
    return replace(row, size_kb=next(iter(values)) if len(values) == 1 else None,
                   size_conflicts=tuple(sorted(values)) if len(values) > 1 else ())


def recover_sizes(rows: list[PhotoRow], scans: list[tuple[list[dict], float, float]],
                  name_end: int, *, table: ExplorerTable | None = None,
                  isolated: bool = False) -> list[PhotoRow]:
    scans_words = [_scan_words(raw, sx, sy) for raw, sx, sy in scans]
    result = []
    for row in rows:
        if row.key in EXPECTED_KB:
            x, y, _, h = row.rect
            center = y + h / 2
            values = _size_values(row)
            clipped: dict[int, int] = {}
            for words in scans_words:
                if table is not None:
                    row_y = table.row_y(x, center)
                    tail = [w for w in words if table.size_start <= w.x < table.size_end
                            and abs(table.row_y(w.x, w.center) - row_y) <= .85 * table.glyph]
                elif isolated:
                    tail = list(words)
                else:
                    tail = [w for w in words if w.x > name_end + 6 * h and abs(w.center - center) <= .85 * h]
                tail.sort(key=lambda w: w.x)
                value = _read_size_cell(tail)
                if value is not None:
                    values.add(value)
                elif isolated and (value := _read_size_cell(tail, clipped_unit=True)) is not None:
                    clipped[value] = clipped.get(value, 0) + 1
            values.update(value for value, count in clipped.items() if count >= 2)
            row = _with_sizes(row, values)
        result.append(row)
    return result


def size_crop(row: PhotoRow, scans: list[tuple[list[dict], float, float]],
              name_end: int, width: int, height: int, *,
              table: ExplorerTable | None = None) -> tuple[int, int, int, int] | None:
    if row.key not in EXPECTED_KB or row.size_kb == EXPECTED_KB[row.key]:
        return None
    x, y, _, h = row.rect
    center = y + h / 2
    glyph = table.glyph if table else h
    half_height = .85 * glyph
    if table is not None:
        left, right = max(0, round(table.size_start)), min(width, round(table.size_end))
        shifts = sorted(((left - x) * table.slope, (right - x) * table.slope))
    else:
        units = [(w["x"] + w["w"]) / sx for words, sx, sy in scans for w in words
                 if w["x"] / sx > name_end + 6 * glyph and abs(w["y"] / sy - y) <= 4 * glyph
                 and (_SIZE_UNIT.fullmatch(w["text"]) or _SIZE.fullmatch(w["text"]))]
        if not units:
            return None
        end = median(units)
        left, right = max(0, round(end - 9 * glyph)), min(width, round(end + 1.5 * glyph))
        shifts = (0, 0)
    top = max(0, round(center + shifts[0] - half_height))
    bottom = min(height, round(center + shifts[1] + half_height))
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
        specific_archive = ((other.key == "x64" and _ARCHIVE_NAME.fullmatch(row.key))
                            or (other.key == "update" and row.key == "update.rpf"))
        prefer_stock = row.key in KNOWN and (other.key not in KNOWN or specific_archive)
        prefer_extra = _is_extra_entry(row.key) and other.key not in KNOWN and not _is_extra_entry(other.key)
        if (row.key == other.key and exact_name) or prefer_stock or prefer_extra:
            best = row
        sizes = set().union(*(_size_values(r) for r in (row, other)
                              if r.key == best.key or (best.key == "update.rpf" and r.key == "update")))
        confirmed = row.key == other.key or best.confirmed
        merged[index] = _with_sizes(PhotoRow(
            best.name, best.key, best.rect, None,
            ("…" in best.name or "..." in best.name)
            or (best.key not in KNOWN and not confirmed), confirmed,
            tuple(dict.fromkeys((other.readings or (other.name,)) + (row.readings or (row.name,)))),
            extra_type=any(r.extra_type for r in (row, other)),
        ), sizes)
    return sorted(merged, key=lambda row: row.rect[1])


def repair_names(rows: list[PhotoRow]) -> list[PhotoRow]:
    def compact(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", _key(name).removesuffix(".dll"))

    rows = _repair_reshade_sequence(rows)
    variants = [(key, compact(key)) for key in ROOT_FILES]
    log_anchors = [row for row in rows
                   if _RESHADE_KEY.fullmatch(row.key) and row.name.casefold() == row.key]
    result = []
    for row in rows:
        if _RESHADE_KEY.fullmatch(row.key) and row.name.casefold() != row.key:
            x, y, w, h = row.rect
            # Use neighboring log names to cover the full filename when OCR missed a fragment.
            nearby = [anchor.rect for anchor in log_anchors if len(anchor.key) == len(row.key)
                      and abs(anchor.rect[0] - x) <= h and abs(anchor.rect[1] - y) <= 16 * h]
            if nearby:
                left = min(x, median(ax for ax, _, _, _ in nearby))
                right = max(x + w, median(ax + aw for ax, _, aw, _ in nearby))
                row = replace(row, rect=(left, y, right - left, h))
            row = replace(row, name="ReShade" + row.key.removeprefix("reshade"))
        if row.key in KNOWN or row.confirmed or _is_extra_entry(row.key) or row.extra_type:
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


def _repair_reshade_sequence(rows: list[PhotoRow]) -> list[PhotoRow]:
    # A damaged name can be recovered between numbered logs from the same
    # Explorer column, if the intervening rows agree with the numbering.
    result = list(rows)
    anchors = [i for i, row in enumerate(rows) if _RESHADE_KEY.fullmatch(row.key)]
    for start, end in zip(anchors, anchors[1:]):
        if not 2 <= end - start <= 4:
            continue
        first, last = rows[start], rows[end]
        a = int(first.key.removeprefix("reshade.log") or 0)
        b = int(last.key.removeprefix("reshade.log") or 0)
        if abs(b - a) != end - start:
            continue
        ax, ay, _, ah = first.rect
        bx, by, _, bh = last.rect
        glyph = max(ah, bh)
        ay, by = ay + ah / 2, by + bh / 2
        pitch = (by - ay) / (end - start)
        if abs(bx - ax) > glyph or not 1.4 * glyph <= pitch <= 3.8 * glyph:
            continue
        for i in range(start + 1, end):
            row = rows[i]
            x, y, _, h = row.rect
            number = a + (i - start) * (1 if b > a else -1)
            key = f"reshade.log{number}"
            if (row.key not in KNOWN and not row.manual and not row.extra_type
                    and not re.search(r"\.(?:ini|dll|asi|fx|exe|png|txt|rpf)$", row.key)
                    and abs(x - ax) <= glyph
                    and abs(y + h / 2 - ay - (i - start) * pitch) <= .25 * pitch
                    and SequenceMatcher(None, row.key, key).ratio() >= .55):
                result[i] = replace(row, key=key)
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
    if folder == "root" and not any(
        row.key in {"steam_api64.dll", ".egstore", "eossdk-win64-shipping.dll"} for row in rows
    ):
        expected = expected | ROCKSTAR_ROOT_FILES
    findings = []
    for index, row in enumerate(rows):
        if row.key in EXPECTED_KB and row.size_conflicts:
            options = " / ".join(f"{size:,} КБ".replace(",", " ") for size in row.size_conflicts)
            findings.append(Finding(row, f"Проверьте размер на фото · OCR прочитал {options}", False))
        elif row.key not in expected:
            if row.manual:
                findings.append(Finding(row, "Лишний файл или папка"))
                continue
            damaged_archive = ((row.key.endswith(".rpf") and len(row.key.split(".")[0]) <= 2)
                               or (len(row.key) <= 10
                               and re.match(r"[x18*]64.*(?:\.r|rpa?p?f)", row.key)
                               and not re.fullmatch(r"x64[a-z]\.rpf", row.key)))
            damaged_launcher = re.match(r"^gta5[ _]*[a-z]{1,2}$", row.name.strip(), re.I)
            if (folder == "root" and row.key == "gta5rf" and index > 0
                    and rows[index - 1].key == "gta5" and row.name.casefold() == "gta5 rf"):
                findings.append(Finding(row, "Возможно GTA5_BE · окончание имени неразборчиво",
                                        False, "GTA5_BE"))
            elif ((_is_extra_entry(row.key) or row.extra_type)
                  and len(row.key) >= 3 and (not re.search(r"…|\.{3}", row.name) or _API_SET_DLL.fullmatch(row.key))
                  and not damaged_archive and not damaged_launcher):
                findings.append(Finding(row, "Лишний файл или папка"))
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
