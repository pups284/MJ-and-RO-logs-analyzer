from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from PySide6.QtCore import (
    QEvent, QObject, QRect, QRectF, QRunnable, QSize, QSignalBlocker, Qt, QThreadPool, Signal,
)
from PySide6.QtGui import QColor, QImage, QImageReader, QKeySequence, QPainter, QPen, QShortcut, QTransform
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSplitter, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from ..bridge import IMAGE_EXTENSIONS, MAX_FILE_BYTES, attachment_name, is_image_name
from ..gta_photos import (
    KNOWN, ExplorerTable, PhotoRow, check_rows, confirm_names, correct_row_name, detect_folder,
    explorer_list_columns, explorer_row_centers, explorer_table, explorer_table_crop, explorer_tile_grid,
    identify_hidden_update,
    keep_name_column, merge_rows, missing_edge_rows, name_crop,
    read_rows, read_tile_rows, recover_sizes, remove_icon_duplicates, repair_names, size_crop,
)
from ..style import SPACE
from ..windows_ocr import recognize_text


_MAX_PIXELS = 32_000_000
_OCR_EDGE = 2500
_TEXT_THRESHOLD = bytes(0 if value <= 150 else 255 for value in range(256))


def _valid_size(size: QSize) -> bool:
    w, h = size.width(), size.height()
    return 0 < w <= 12000 and 0 < h <= 12000 and w * h <= _MAX_PIXELS


def _read_image(path: str) -> QImage:
    if Path(path).stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Размер файла превышает 64 МБ.")
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    if not _valid_size(reader.size()):
        raise ValueError("Не удалось прочитать размеры фото или разрешение слишком большое.")
    image = reader.read()
    if image.isNull():
        raise ValueError(f"Не удалось открыть фото. {reader.errorString()}")
    return image


def _stretch_contrast(image: QImage) -> QImage:
    pixels = image.bits()
    raw = bytes(pixels)
    sample = Counter(raw[::17])
    trim = sum(sample.values()) * .008
    bounds = []
    for values in (range(256), range(255, -1, -1)):
        remaining = trim
        for value in values:
            remaining -= sample[value]
            if remaining < 0:
                bounds.append(value)
                break
    low, high = bounds
    if high > low:
        lut = bytes(max(0, min(255, (v - low) * 255 // (high - low))) for v in range(256))
        pixels[:] = raw.translate(lut)
    return image


def _smooth_names(image: QImage, factor: float) -> QImage:
    return image.scaled(
        (image.size() / factor).expandedTo(QSize(1, 1)), Qt.IgnoreAspectRatio, Qt.SmoothTransformation
    ).scaled(image.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def _scan_name_strips(image: QImage, left: int, right: int, rows: list[PhotoRow], work: Path,
                      table: ExplorerTable | None,
                      scans: list[tuple[list[dict], float, float]],
                      list_grid: tuple[list[tuple[float, float]], float] | None = None) -> list[PhotoRow]:
    if not rows:
        return []
    height = median(row.rect[3] for row in rows)
    centers = [(x, y + h / 2) for x, y, _, h in (row.rect for row in rows)]
    grid = list_grid or explorer_row_centers(rows)
    pitch = grid[1] if grid else 2.4 * height
    targets = [center for i, (row, center) in enumerate(zip(rows, centers))
               if row.doubtful or (row.key not in KNOWN and not row.confirmed)
               or (row.key == "x64" and any(other.key.startswith("x64") and other.key.endswith(".rpf")
                                            for other in rows[max(0, i - 1):i + 2]))]
    gaps = [(x, y) for x, y in grid[0] if all(abs(y - cy) > pitch / 3 for _, cy in centers)] if grid else []
    if grid and table:
        gaps.extend(missing_edge_rows(centers, pitch, table, scans))
    targets.extend(gaps)
    if not targets:
        return []
    original = image
    image = image.convertToFormat(QImage.Format_Grayscale8)
    samples = [image.pixelColor(max(left, right - 3), y).red()
               for y in range(0, image.height(), max(1, image.height() // 10))]
    if sum(samples) < len(samples) * 128:
        image.invertPixels()
    slot_height, strip_height, padding = 72, 48, 12
    source_height = max(1, round(pitch * .78))
    output = []
    column_left = left
    for start in range(0, len(targets), 32):
        strips = []
        for x, y in targets[start:start + 32]:
            left = max(0, round(x - pitch * .16))
            top = max(0, round(y - source_height / 2))
            width = max(1, right - left)
            scaled_width = min(1400, round(width * strip_height / source_height))
            strips.append((left, top, width, max(1, scaled_width)))
        atlas = QImage(max(strip[3] for strip in strips) + padding * 2,
                       len(strips) * slot_height, QImage.Format_RGB32)
        atlas.fill(Qt.white)
        painter = QPainter(atlas)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        for i, (left, top, width, scaled_width) in enumerate(strips):
            part = image.copy(left, top, width, source_height)
            if pitch >= 26:
                part = _smooth_names(part, max(1.3, min(3.2, pitch / 30)))
            part = _stretch_contrast(part)
            painter.drawImage(QRect(padding, i * slot_height + padding, scaled_width, strip_height), part)
        painter.end()
        atlas = atlas.convertToFormat(QImage.Format_Grayscale8)
        for threshold in (False, True):
            if threshold:
                pixels = atlas.bits()
                pixels[:] = bytes(pixels).translate(_TEXT_THRESHOLD)
            if not atlas.save(str(work), "PNG"):
                continue
            words = []
            for word in recognize_text(work).words:
                slot = int((word["y"] + word["h"] / 2) // slot_height)
                if not 0 <= slot < len(strips):
                    continue
                left, top, width, scaled_width = strips[slot]
                sx, sy = width / scaled_width, source_height / strip_height
                words.append({
                    "text": word["text"],
                    "x": left + (word["x"] - padding) * sx,
                    "y": top + (word["y"] - slot * slot_height - padding) * sy,
                    "w": word["w"] * sx, "h": word["h"] * sy,
                })
            output = merge_rows(output, read_rows(words, table=table))
    # A short filename can disappear in the batch even when its table row is visible.
    for x, y in gaps:
        if any(abs(y - (row.rect[1] + row.rect[3] / 2)) <= pitch / 3 for row in output):
            continue
        x = max(column_left, round(x - pitch * .16))
        cell_height = max(1, round(.96 * pitch))
        top = max(0, round(y - cell_height / 2))
        cell_width = max(1, right - x)
        short_width = min(cell_width, max(1, round(pitch * 3.4)))
        for width in dict.fromkeys((cell_width, short_width)):
            cell = original.copy(x, top, width, cell_height)
            enlarged = cell.scaledToHeight(max(36, min(76, round(cell_height * 3.25))))
            if not enlarged.save(str(work), "PNG"):
                continue
            recognized = recognize_text(work)
            found = read_rows(recognized.words, enlarged.width() / cell.width(),
                              enlarged.height() / cell.height(), x, top, table=table)
            if width < cell_width:
                found = [row for row in found if row.rect[0] + row.rect[2] < x + width - 2]
            if found:
                output = merge_rows(output, found)
                break
    return output


@dataclass
class Photo:
    path: str
    rows: list[PhotoRow] | None = None
    error: str = ""
    folder: str = "auto"
    image: QImage | None = None
    mark_overrides: dict[int, bool] = field(default_factory=dict)

    def read_image(self) -> QImage:
        return QImage(self.image) if self.image is not None else _read_image(self.path)


class _PhotoPreview(QLabel):
    def __init__(self):
        super().__init__("Загрузите фото списка файлов GTA V.")
        self.image = QImage()

    def paintEvent(self, event):
        if self.image.isNull():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(self.rect(), self.image)
        painter.end()


class _MarkDelegate(QStyledItemDelegate):
    def editorEvent(self, event, model, option, index):
        if (event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
                and option.rect.contains(event.position().toPoint())
                and index.flags() & Qt.ItemIsUserCheckable and index.flags() & Qt.ItemIsEnabled):
            checked = index.data(Qt.CheckStateRole) in (Qt.Checked, Qt.Checked.value)
            return model.setData(index, Qt.Unchecked if checked else Qt.Checked, Qt.CheckStateRole)
        return super().editorEvent(event, model, option, index)


def _marked_rectangles(rows: list[PhotoRow], selected: set[int]) -> list[QRectF]:
    rectangles: list[QRectF] = []
    grid = explorer_row_centers(rows)
    previous = None
    for index, row in enumerate(rows):
        if index not in selected:
            previous = None
            continue
        rect = QRectF(*row.rect)
        if previous is not None:
            glyph = max(previous.height(), rect.height())
            limit = grid[1] * 1.35 if grid else 2.5 * glyph
            distance = rect.center().y() - previous.center().y()
            if 0 < distance <= limit and abs(rect.left() - previous.left()) <= 1.5 * glyph:
                rectangles[-1] = rectangles[-1].united(rect)
                previous = rect
                continue
        rectangles.append(rect)
        previous = rect
    return rectangles


class _PhotoSignals(QObject):
    finished = Signal(object, object)


class _ReadPhoto(QRunnable):
    def __init__(self, photo: Photo):
        super().__init__()
        self.photo = photo
        self.signals = _PhotoSignals()

    def run(self):
        result = Photo(self.photo.path)
        try:
            image = self.photo.read_image()
            to_original = None
            with TemporaryDirectory(prefix="mla-ocr-") as directory:
                work = Path(directory) / "photo.png"

                def scan(source: QImage, edge: int, offset: int = 0, top: int = 0, *,
                         contrast: bool = False, table: ExplorerTable | None = None):
                    size = QSize(source.size())
                    size.scale(edge, edge, Qt.KeepAspectRatio)
                    size = size.expandedTo(QSize(1, 1))
                    scaled = (source.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                              if size != source.size() else source)
                    if contrast:
                        scaled = _stretch_contrast(scaled.convertToFormat(QImage.Format_Grayscale8))
                    if not scaled.save(str(work), "PNG"):
                        raise ValueError("Не удалось подготовить фото к распознаванию.")
                    recognized = recognize_text(work)
                    sx, sy = scaled.width() / source.width(), scaled.height() / source.height()
                    words = [{**w, "x": w["x"] + offset * sx, "y": w["y"] + top * sy}
                             for w in recognized.words] if offset or top else recognized.words
                    return read_rows(words, sx, sy, table=table), (words, sx, sy), recognized.angle

                source = image
                edge = max(image.width(), image.height())
                original, first_scan, angle = scan(source, min(edge, _OCR_EDGE))
                initial_aligned = None
                if .5 <= abs(angle) <= 15:
                    transform = QTransform().rotate(-angle)
                    matrix = QImage.trueMatrix(transform, image.width(), image.height())
                    to_original, _ = matrix.inverted()
                    if source is image:
                        words, sx, sy = first_scan
                        aligned = []
                        for w in words:
                            rect = matrix.mapRect(QRectF(w["x"] / sx, w["y"] / sy,
                                                         w["w"] / sx, w["h"] / sy))
                            aligned.append(dict(text=w["text"], x=rect.x(), y=rect.y(),
                                                w=rect.width(), h=rect.height()))
                        initial_aligned = (aligned, 1, 1)
                    image = image.transformed(transform, Qt.SmoothTransformation)
                    source = image
                    edge = max(source.width(), source.height())
                    original, first_scan, _ = scan(source, min(edge, _OCR_EDGE))
                alternate = min(edge * 3 // 2, _OCR_EDGE) if edge < 2000 else 1700
                heights = [w["h"] / first_scan[2] for w in first_scan[0] if w["h"] > 0]
                if heights and median(heights) < 10 and edge < 1400:
                    # Small screenshots need more than a 1.5x pass to separate thin strokes.
                    alternate = min(round(edge * 3.2), _OCR_EDGE)
                alternate_rows, second_scan, _ = scan(source, alternate)
                result.rows = merge_rows(original, alternate_rows)
                scans = [first_scan, second_scan]
                columns = explorer_list_columns(scans)
                if columns:
                    tiles = explorer_tile_grid(scans, columns)

                    def read_column(ocr_scan, column):
                        if tiles is not None:
                            return read_tile_rows(*ocr_scan, column=column, grid=tiles)
                        return read_rows(*ocr_scan, table=column)

                    result.rows = []
                    initial_rows = [merge_rows(read_column(first_scan, column),
                                               read_column(second_scan, column))
                                    for column in columns]
                    grids = [] if tiles else [grid for rows in initial_rows if (grid := explorer_row_centers(rows))]
                    for column, rows in zip(columns, initial_rows):
                        left = max(0, round(column.name_start - column.glyph))
                        top = max(0, round(column.header_bottom))
                        right = min(image.width(), round(column.date_start))
                        detail = image.copy(left, top, right - left, image.height() - top)
                        _, focused, _ = scan(detail, min(_OCR_EDGE, detail.height() * 4), left, top)
                        rows = merge_rows(rows, read_column(focused, column))
                        if tiles is None:
                            grid = None
                            if grids and rows:
                                points, pitch = max(grids, key=lambda grid: len(grid[0]))
                                first_y, last_y = rows[0].rect[1], rows[-1].rect[1] + column.glyph
                                grid = ([(column.name_start, y) for _, y in points if first_y <= y <= last_y], pitch)
                            strips = _scan_name_strips(image, left, right, rows, work, column, [], grid)
                            rows = merge_rows(rows, strips)
                        rows = repair_names(rows)
                        result.rows.extend(confirm_names(rows, [*scans, focused]))
                else:
                    table_top = None
                    layout = explorer_table(scans, image.width(), result.rows)
                    if layout is not None:
                        table_rows = merge_rows(read_rows(*first_scan, table=layout),
                                                read_rows(*second_scan, table=layout))
                        table_rows = identify_hidden_update(table_rows)
                        if detect_folder(table_rows):
                            result.rows = table_rows
                        else:
                            layout = None
                    if initial_aligned is not None:
                        scans.append(initial_aligned)
                    if layout is None and (not detect_folder(result.rows)
                                           or sum(row.key in KNOWN for row in result.rows) < 3):
                        table = explorer_table_crop(scans, image.width(), image.height())
                        if table:
                            left, top, width, height, header_bottom = table
                            detail = image.copy(left, top, width, height)
                            rows, focused_scan, _ = scan(detail, 2000, left, top)
                            other_rows, other_scan, _ = scan(detail, 1750, left, top)
                            focused = identify_hidden_update(merge_rows(rows, other_rows))
                            if detect_folder(focused):
                                result.rows = focused
                                table_top = header_bottom
                                scans = [focused_scan, other_scan, *scans]
                    if layout is None:
                        crop = name_crop(result.rows, scans, image.width())
                    else:
                        crop = (max(0, round(layout.name_start - .85 * layout.glyph)),
                                round(layout.date_start))
                    if crop and crop[1] > crop[0]:
                        left, right = crop
                        result.rows = keep_name_column(result.rows, scans, right, table_top, table=layout)
                        strips = _scan_name_strips(image, left, right, result.rows, work, layout, scans)
                        result.rows = merge_rows(result.rows, strips)
                        result.rows = identify_hidden_update(repair_names(remove_icon_duplicates(result.rows)))
                        if layout is None:
                            layout = explorer_table(scans, image.width(), result.rows)
                        result.rows = recover_sizes(result.rows, scans, right, table=layout)
                        for i, row in enumerate(result.rows):
                            size_box = size_crop(row, scans, right, image.width(), image.height(), table=layout)
                            if size_box is None:
                                continue
                            x, y, width, height = size_box
                            cell = image.copy(x, y, width, height)
                            size_scans = []
                            for scale in (3, 2):
                                edge = min(_OCR_EDGE, max(width, height) * scale)
                                _, numeric_scan, _ = scan(cell, edge, x, y, contrast=True)
                                size_scans.append(numeric_scan)
                            result.rows[i], = recover_sizes([row], size_scans, right, table=layout, isolated=True)
                    result.rows = keep_name_column(
                        result.rows, scans, crop[1] if crop else None, table_top, table=layout
                    )
                    if layout is not None or table_top is not None:
                        result.rows = confirm_names(result.rows, scans)
                if to_original is not None:
                    for i, row in enumerate(result.rows):
                        rect = to_original.mapRect(QRectF(*row.rect))
                        result.rows[i] = replace(row, rect=(rect.x(), rect.y(), rect.width(), rect.height()))
        except Exception as exc:
            result.error = str(exc)
        self.signals.finished.emit(self.photo, result)


class PhotosTab(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.photos: list[Photo] = []
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.selected_photo: Photo | None = None
        self.original = QImage()
        self.rendered = QImage()
        self.zoom: float | None = None

        layout = QVBoxLayout(self)
        layout.setSpacing(SPACE["sm"])
        toolbar = QHBoxLayout()
        self.load = QPushButton("Загрузить фото…")
        self.load.setObjectName("Primary")
        self.load.clicked.connect(self._pick_files)
        toolbar.addWidget(self.load)
        clear = QPushButton("Очистить список")
        clear.clicked.connect(self._clear)
        toolbar.addWidget(clear)
        toolbar.addStretch()
        fit = QPushButton("Вписать")
        fit.clicked.connect(lambda: self._set_zoom(None))
        toolbar.addWidget(fit)
        full_size = QPushButton("100%")
        full_size.clicked.connect(lambda: self._set_zoom(1.0))
        toolbar.addWidget(full_size)
        self.copy = QPushButton("Копировать фото")
        self.copy.clicked.connect(self._copy_photo)
        toolbar.addWidget(self.copy)
        layout.addLayout(toolbar)

        panes = QSplitter()
        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.addWidget(QLabel("Фотографии"))
        self.files = QListWidget()
        self.files.currentRowChanged.connect(self._select)
        side_layout.addWidget(self.files, 1)
        side_layout.addWidget(QLabel("Папка на выбранном фото"))
        self.folder = QComboBox()
        self.folder.addItem("Определить автоматически", "auto")
        self.folder.addItem("Корневая папка GTA V", "root")
        self.folder.addItem("Папка update", "update")
        self.folder.currentIndexChanged.connect(self._change_folder)
        side_layout.addWidget(self.folder)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        side_layout.addWidget(self.status)
        self.findings = QListWidget()
        self.findings.setWordWrap(True)
        self.findings.setAccessibleName("Рамки на фото")
        self.findings.setItemDelegate(_MarkDelegate(self.findings))
        self.findings.itemChanged.connect(self._toggle_finding)
        self.findings.itemDoubleClicked.connect(self._correct_name)
        side_layout.addWidget(QLabel("Рамки на фото"))
        side_layout.addWidget(self.findings, 2)
        panes.addWidget(side)

        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignCenter)
        self.preview = _PhotoPreview()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setToolTip("Ctrl+колесо мыши — изменить масштаб")
        self.scroll.setWidget(self.preview)
        self.scroll.viewport().installEventFilter(self)
        panes.addWidget(self.scroll)
        panes.setStretchFactor(1, 1)
        panes.setSizes([320, 850])
        layout.addWidget(panes, 1)
        QShortcut(QKeySequence(QKeySequence.Paste), self, activated=self._paste_photo)
        self._select(-1)

    def _append_photo(self, photo: Photo) -> int:
        index = len(self.photos)
        self.photos.append(photo)
        self.files.addItem(attachment_name(Path(photo.path).name))
        self.files.item(index).setToolTip(photo.path)
        job = _ReadPhoto(photo)
        job.signals.finished.connect(self._finished)
        self.pool.start(job)
        return index

    def add_photos(self, paths: list[str]) -> bool:
        first = None
        for path in dict.fromkeys(paths):
            if not is_image_name(path) or not Path(path).is_file():
                continue
            index = next((i for i, photo in enumerate(self.photos) if photo.path == path), None)
            if index is None:
                index = self._append_photo(Photo(path))
            if first is None:
                first = index
        if first is not None:
            self.files.setCurrentRow(first)
        return first is not None

    def _paste_photo(self):
        image = QApplication.clipboard().image()
        if image.isNull():
            return
        if not _valid_size(image.size()):
            self.window().statusBar().showMessage("Разрешение фото из буфера слишком большое.", 4000)
            return
        index = self._append_photo(Photo(f"Фото из буфера {len(self.photos) + 1}", image=image))
        self.files.setCurrentRow(index)

    def _pick_files(self):
        formats = " ".join(f"*{ext}" for ext in sorted(IMAGE_EXTENSIONS))
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите фото", "", f"Фото ({formats})")
        self.add_photos(paths)

    def _clear(self):
        self.pool.clear()
        self.photos.clear()
        self.files.clear()

    def _finished(self, started: Photo, result: Photo):
        for i, photo in enumerate(self.photos):
            if photo is started:
                photo.rows, photo.error = result.rows, result.error
                current = self.files.currentRow()
                if current >= i:
                    self._select(current)
                return

    def _change_folder(self):
        index = self.files.currentRow()
        if 0 <= index < len(self.photos):
            self.photos[index].folder = self.folder.currentData()
            self._select(index)

    def _toggle_finding(self, item: QListWidgetItem):
        photo = self.selected_photo
        if photo is None:
            return
        index, finding = item.data(Qt.UserRole)
        marked = item.checkState() == Qt.Checked
        photo.mark_overrides[index] = marked
        self._render_marks(photo)

    def _correct_name(self, item: QListWidgetItem):
        photo = self.selected_photo
        if photo is None or photo.rows is None:
            return
        index, finding = item.data(Qt.UserRole)
        if finding.mark or finding.row.key in KNOWN:
            return
        name, accepted = QInputDialog.getText(
            self, "Уточнить имя файла", "Имя файла на фото",
            text=finding.suggested_name or finding.row.name,
        )
        name = name.strip()
        if accepted and name and photo.rows[index] is finding.row:
            photo.rows[index] = correct_row_name(photo.rows[index], name)
            if self.selected_photo is photo:
                self._select(self.files.currentRow())

    def _select(self, index: int):
        photo = self.photos[index] if 0 <= index < len(self.photos) else None
        self.findings.clear()
        self.folder.setEnabled(photo is not None)
        if photo:
            self.folder.blockSignals(True)
            self.folder.setCurrentIndex(self.folder.findData(photo.folder))
            self.folder.blockSignals(False)
        if photo is not self.selected_photo:
            self.selected_photo = photo
            self.zoom = None
            try:
                self.original = photo.read_image() if photo else QImage()
            except (OSError, ValueError):
                self.original = QImage()

        self.rendered = self.original
        if not photo:
            message = "Добавьте снимки из Discord, перетащите их сюда или вставьте через Ctrl+V."
        elif photo.error:
            message = photo.error
        elif photo.rows is None:
            message = "Распознаю текст на фото…"
        elif not photo.rows:
            message = "Не удалось прочитать список. Нужен чёткий снимок Проводника в режиме «Таблица»."
        else:
            folder = detect_folder(photo.rows) if photo.folder == "auto" else photo.folder
            if folder:
                seen = self._earlier_marks(index, folder)
                row_indexes = {id(row): i for i, row in enumerate(photo.rows)}
                with QSignalBlocker(self.findings):
                    for finding in check_rows(photo.rows, folder):
                        row_index = row_indexes[id(finding.row)]
                        entry = QListWidgetItem(f"{finding.row.name} — {finding.reason}")
                        entry.setData(Qt.UserRole, (row_index, finding))
                        entry.setFlags(entry.flags() | Qt.ItemIsUserCheckable)
                        key = (finding.row.key, finding.reason)
                        repeated = finding.mark and key in seen
                        marked = photo.mark_overrides.get(row_index, finding.mark and not repeated)
                        if marked:
                            seen.add(key)
                        entry.setCheckState(Qt.Checked if marked else Qt.Unchecked)
                        tip = "Щёлкните по строке, чтобы показать или скрыть рамку возле файла"
                        if repeated:
                            tip = "Этот файл уже отмечен. Щёлкните, чтобы добавить рамку и здесь."
                        if not finding.mark and finding.row.key not in KNOWN:
                            tip += "\nДважды щёлкните по имени, чтобы его уточнить"
                        entry.setToolTip(tip)
                        self.findings.addItem(entry)
                self._render_marks(photo)
                return
            else:
                message = "Папка не определена. Выберите её в списке выше."
        self.status.setText(message)
        self.copy.setEnabled(not self.rendered.isNull() and photo is not None
                             and photo.rows is not None and not photo.error)
        self._refresh_preview()

    def _earlier_marks(self, index: int, folder: str) -> set[tuple[str, str]]:
        seen = set()
        for photo in self.photos[:index]:
            if not photo.rows or photo.error:
                continue
            previous_folder = detect_folder(photo.rows) if photo.folder == "auto" else photo.folder
            if previous_folder != folder:
                continue
            row_indexes = {id(row): i for i, row in enumerate(photo.rows)}
            for finding in check_rows(photo.rows, folder):
                row_index = row_indexes[id(finding.row)]
                if photo.mark_overrides.get(row_index, finding.mark):
                    seen.add((finding.row.key, finding.reason))
        return seen

    def _render_marks(self, photo: Photo):
        if photo.rows is None:
            return
        folder = detect_folder(photo.rows) if photo.folder == "auto" else photo.folder
        selected = set()
        pending = 0
        for i in range(self.findings.count()):
            entry = self.findings.item(i)
            index, finding = entry.data(Qt.UserRole)
            if entry.checkState() == Qt.Checked:
                selected.add(index)
            elif not finding.mark:
                pending += 1
        marked = _marked_rectangles(photo.rows, selected)
        self.rendered = self.original
        if marked and not self.original.isNull():
            self.rendered = self.original.convertToFormat(QImage.Format_ARGB32)
            painter = QPainter(self.rendered)
            thickness = max(2, min(6, median(photo.rows[i].rect[3] for i in selected) / 4))
            painter.setPen(QPen(QColor("#FF2525"), thickness))
            margin = thickness + 1
            bounds = QRectF(self.rendered.rect()).adjusted(
                thickness / 2, thickness / 2, -thickness / 2, -thickness / 2
            )
            for rect in marked:
                rect.adjust(-margin, -margin, margin, margin)
                painter.drawRect(rect.intersected(bounds))
            painter.end()
        title = "Корневая папка GTA V" if folder == "root" else "Папка update"
        message = f"{title} · строк прочитано: {len(photo.rows)} · рамок: {len(marked)}"
        if pending:
            message += f" · проверить вручную: {pending}"
        self.status.setText(message)
        self.copy.setEnabled(not self.rendered.isNull())
        self._refresh_preview()

    def _copy_photo(self):
        if self.copy.isEnabled():
            QApplication.clipboard().setImage(self.rendered)
            self.window().statusBar().showMessage("Фото скопировано в буфер обмена", 3000)

    def _set_zoom(self, scale: float | None):
        self.zoom = scale
        self._refresh_preview()

    def _refresh_preview(self):
        self.preview.image = self.rendered
        if self.rendered.isNull():
            self.preview.adjustSize()
        else:
            size = self.rendered.size()
            if self.zoom is None:
                available = self.scroll.viewport().size() - QSize(4, 4)
                size.scale(size.boundedTo(available.expandedTo(QSize(1, 1))), Qt.KeepAspectRatio)
            else:
                size = (size * self.zoom).expandedTo(QSize(1, 1))
            self.preview.resize(size)
        self.preview.update()

    def eventFilter(self, obj, event):
        if obj is self.scroll.viewport():
            if event.type() == QEvent.Resize and self.zoom is None:
                self._refresh_preview()
            elif (event.type() == QEvent.Wheel and event.modifiers() & Qt.ControlModifier
                  and not self.rendered.isNull()):
                steps = event.angleDelta().y() / 120 or event.pixelDelta().y() / 40
                if steps:
                    point = event.position()
                    before = self.preview.size()
                    relative = point - self.preview.pos()
                    scale = self.zoom or before.width() / self.rendered.width()
                    self._set_zoom(max(min(.05, scale), min(4.0, scale * 1.2 ** steps)))
                    for bar, delta in (
                        (self.scroll.horizontalScrollBar(),
                         relative.x() * self.preview.width() / before.width() + self.preview.x() - point.x()),
                        (self.scroll.verticalScrollBar(),
                         relative.y() * self.preview.height() / before.height() + self.preview.y() - point.y()),
                    ):
                        bar.setValue(bar.value() + round(delta))
                event.accept()
                return True
        return super().eventFilter(obj, event)
