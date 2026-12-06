from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QKeySequence, QPainter, QPen, QShortcut, QTransform
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget,
)

from ..bridge import IMAGE_EXTENSIONS, MAX_FILE_BYTES, is_image_name
from ..gta_photos import (
    KNOWN, PhotoRow, check_rows, confirm_names, correct_row_name, detect_folder, explorer_row_centers,
    explorer_table_crop, identify_hidden_update, keep_name_column, merge_rows, name_crop,
    read_rows, recover_sizes, remove_icon_duplicates, repair_names, size_crop,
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


def _scan_name_strips(image: QImage, right: int, rows: list[PhotoRow], work: Path) -> list[PhotoRow]:
    grid = explorer_row_centers(rows)
    if grid is None:
        return []
    centers, pitch = grid
    if len(centers) == len(rows) and all(row.key in KNOWN or row.confirmed for row in rows):
        return []
    slot_height, strip_height, padding = 72, 48, 12
    source_height = round(pitch * .78)
    output = []
    for start in range(0, len(centers), 32):
        strips = []
        for x, y in centers[start:start + 32]:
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
            part = _stretch_contrast(_smooth_names(part, max(1.3, min(3.2, pitch / 30))))
            painter.drawImage(QRect(padding, i * slot_height + padding, scaled_width, strip_height), part)
        painter.end()
        atlas = atlas.convertToFormat(QImage.Format_Grayscale8)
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
        output = merge_rows(output, read_rows(words))
    return output


@dataclass
class Photo:
    path: str
    rows: list[PhotoRow] | None = None
    error: str = ""
    folder: str = "auto"
    image: QImage | None = None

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
                         contrast: bool = False):
                    size = QSize(source.size())
                    size.scale(edge, edge, Qt.KeepAspectRatio)
                    scaled = (source.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                              if size != source.size() else source)
                    if contrast:
                        scaled = _stretch_contrast(scaled.convertToFormat(QImage.Format_Grayscale8))
                    if not scaled.save(str(work), "PNG"):
                        raise ValueError("Не удалось подготовить фото к распознаванию.")
                    recognized = recognize_text(work)
                    sx, sy = scaled.width() / source.width(), scaled.height() / source.height()
                    words = [{**w, "x": w["x"] + offset * sx, "y": w["y"] + top * sy}
                             for w in recognized.words] if offset or top else recognized.words
                    return read_rows(words, sx, sy), (words, sx, sy), recognized.angle

                source = image
                if image.width() > _OCR_EDGE and image.width() > image.height() * 1.5:
                    width = min(_OCR_EDGE, max(1800, image.height()))
                    detail = image.copy(0, 0, width, image.height())
                    detail_rows, detail_scan, detail_angle = scan(
                        detail, min(_OCR_EDGE, max(detail.width(), detail.height()))
                    )
                    if detect_folder(detail_rows) and (
                        len(detail_rows) >= 2 or any(row.size_kb is not None for row in detail_rows)
                    ):
                        source = detail
                edge = max(source.width(), source.height())
                if source is image:
                    original, first_scan, angle = scan(source, min(edge, _OCR_EDGE))
                else:
                    original, first_scan, angle = detail_rows, detail_scan, detail_angle
                initial_aligned = None
                if .5 <= abs(angle) <= 15:
                    transform = QTransform().rotate(-angle)
                    matrix = QImage.trueMatrix(transform, image.width(), image.height())
                    to_original, _ = matrix.inverted()
                    if source is image:
                        center = QPointF(image.width() / 2, image.height() / 2)
                        shift = matrix.map(center) - center
                        words, sx, sy = first_scan
                        initial_aligned = ([{**w, "x": w["x"] + shift.x() * sx,
                                             "y": w["y"] + shift.y() * sy}
                                            for w in words], sx, sy)
                    image = image.transformed(transform, Qt.SmoothTransformation)
                    source = image
                    edge = max(source.width(), source.height())
                    original, first_scan, _ = scan(source, min(edge, _OCR_EDGE))
                alternate = min(edge * 3 // 2, _OCR_EDGE) if edge < 2000 else 1700
                alternate_rows, second_scan, _ = scan(source, alternate)
                result.rows = merge_rows(original, alternate_rows)
                scans = [first_scan, second_scan]
                table_top = None
                if initial_aligned is not None:
                    scans.append(initial_aligned)
                if not detect_folder(result.rows) or sum(row.key in KNOWN for row in result.rows) < 3:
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
                crop = name_crop(result.rows, scans, image.width())
                if crop and crop[1] > crop[0]:
                    left, right = crop
                    names = image.copy(left, 0, right - left, image.height())
                    names = names.convertToFormat(QImage.Format_Grayscale8)
                    samples = [names.pixelColor(names.width() - 3, y).red()
                               for y in range(0, names.height(), max(1, names.height() // 10))]
                    if sum(samples) < len(samples) * 128:
                        names.invertPixels()
                    base_names = _smooth_names(names, 2) if image.height() > _OCR_EDGE else names
                    # Preserve small letters on tall photos instead of shrinking the whole column.
                    bands = [(0, names.height())]
                    if names.height() > _OCR_EDGE:
                        middle = names.height() // 2
                        bands = [(0, middle + 40), (middle - 40, names.height())]
                    for top, bottom in bands:
                        band = base_names.copy(0, top, names.width(), bottom - top)
                        edge = min(max(band.width(), band.height()) * 2, _OCR_EDGE)
                        cropped_rows, _, _ = scan(band, edge, left, top)
                        result.rows = merge_rows(result.rows, cropped_rows)
                    result.rows = keep_name_column(result.rows, scans, right, table_top)
                    anchors = [row for row in result.rows if row.key in KNOWN]
                    uncertain = [row for row in result.rows if row.key not in KNOWN and not row.confirmed]
                    partial_archive = any(a.key == "x64" and b.key.endswith(".rpf")
                                          or b.key == "x64" and a.key.endswith(".rpf")
                                          for a, b in zip(result.rows, result.rows[1:]))
                    if anchors and (image.height() > _OCR_EDGE or uncertain or partial_archive):
                        height = median(row.rect[3] for row in anchors)
                        top = max(0, round(min(row.rect[1] for row in anchors) - 4 * height))
                        bottom = min(image.height(), round(max(row.rect[1] for row in anchors) + 6 * height))
                        band = names.copy(0, top, names.width(), bottom - top)
                        if image.height() > _OCR_EDGE:
                            scale, factors = min(max(band.width(), band.height()), _OCR_EDGE), (3.2,)
                        else:
                            scale, factors = 1600, (1.35, 1.0)
                        for factor in factors:
                            variant = _stretch_contrast(_smooth_names(band, factor))
                            refined, _, _ = scan(variant, scale, left, top)
                            result.rows = keep_name_column(merge_rows(result.rows, refined), scans, right, table_top)
                        grayscale = image.convertToFormat(QImage.Format_Grayscale8)
                        if sum(samples) < len(samples) * 128:
                            grayscale.invertPixels()
                        strips = _scan_name_strips(grayscale, right, result.rows, work)
                        result.rows = merge_rows(result.rows, strips)
                    result.rows = identify_hidden_update(repair_names(remove_icon_duplicates(result.rows)))
                    result.rows = recover_sizes(result.rows, scans, right)
                    size_box = size_crop(result.rows, scans, right, image.width(), image.height())
                    if size_box:
                        x, y, width, height = size_box
                        cell = image.copy(x, y, width, height)
                        size_scans = list(scans)
                        for scale in (3, 2):
                            edge = min(_OCR_EDGE, max(width, height) * scale)
                            _, numeric_scan, _ = scan(cell, edge, x, y, contrast=True)
                            size_scans.append(numeric_scan)
                            result.rows = recover_sizes(result.rows, size_scans, right)
                            if not size_crop(result.rows, scans, right, image.width(), image.height()):
                                break
                result.rows = keep_name_column(
                    result.rows, scans, crop[1] if crop else None, table_top
                )
                if table_top is not None:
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
        self.findings.itemDoubleClicked.connect(self._correct_name)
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
        self.files.addItem(Path(photo.path).name)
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
                if self.files.currentRow() == i:
                    self._select(i)
                return

    def _change_folder(self):
        index = self.files.currentRow()
        if 0 <= index < len(self.photos):
            self.photos[index].folder = self.folder.currentData()
            self._select(index)

    def _correct_name(self, item: QListWidgetItem):
        finding = item.data(Qt.UserRole)
        photo = self.selected_photo
        if finding is None or photo is None or photo.rows is None:
            return
        name, accepted = QInputDialog.getText(
            self, "Уточнить имя файла", "Имя файла на фото",
            text=finding.suggested_name or finding.row.name,
        )
        name = name.strip()
        if accepted and name and finding.row in photo.rows:
            index = photo.rows.index(finding.row)
            photo.rows[index] = correct_row_name(finding.row, name)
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
                findings = check_rows(photo.rows, folder)
                marked = [item for item in findings if item.mark]
                for item in findings:
                    entry = QListWidgetItem(f"{item.row.name} — {item.reason}")
                    if not item.mark and item.row.key not in KNOWN:
                        entry.setData(Qt.UserRole, item)
                        entry.setToolTip("Дважды щёлкните, чтобы уточнить имя файла")
                    self.findings.addItem(entry)
                if marked and not self.original.isNull():
                    self.rendered = self.original.convertToFormat(QImage.Format_ARGB32)
                    painter = QPainter(self.rendered)
                    for item in marked:
                        rect = QRectF(*item.row.rect)
                        thickness = max(2, min(6, rect.height() / 4))
                        painter.setPen(QPen(QColor("#FF2525"), thickness))
                        margin = thickness + 1
                        rect.adjust(-margin, -margin, margin, margin)
                        bounds = QRectF(self.rendered.rect()).adjusted(
                            thickness / 2, thickness / 2, -thickness / 2, -thickness / 2
                        )
                        painter.drawRect(rect.intersected(bounds))
                    painter.end()
                title = "Корневая папка GTA V" if folder == "root" else "Папка update"
                message = f"{title} · строк прочитано: {len(photo.rows)} · рамок: {len(marked)}"
                if len(findings) > len(marked):
                    message += f" · проверить вручную: {len(findings) - len(marked)}"
            else:
                message = "Папка не определена. Выберите её в списке выше."
        self.status.setText(message)
        self.copy.setEnabled(not self.rendered.isNull() and photo is not None
                             and photo.rows is not None)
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
