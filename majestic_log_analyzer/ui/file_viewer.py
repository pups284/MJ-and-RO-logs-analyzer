from __future__ import annotations

import re
from array import array
from bisect import bisect_right
from typing import Callable, Optional

from PySide6.QtCore import (
    QEvent, QRect, QSize, Qt, QTimer, QRegularExpression, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontDatabase, QKeySequence, QPainter, QPen,
    QShortcut, QSyntaxHighlighter, QTextCharFormat, QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialogButtonBox, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
    QTextEdit, QVBoxLayout, QWidget,
)

from ..platform_win import apply_dark_title_bar
from ..style import SPACE, theme_tokens
from .common import card_frame, section_label


_MONO_CANDIDATES = (
    "Cascadia Mono", "Cascadia Code", "JetBrains Mono",
    "Consolas", "Courier New", "Menlo", "Monaco", "DejaVu Sans Mono",
)


def _pick_mono_font() -> QFont:
    families = set(QFontDatabase.families())
    font = QFont()
    font.setFamily(next(
        (name for name in _MONO_CANDIDATES if name in families), "monospace"
    ))
    font.setStyleHint(QFont.Monospace)
    font.setFixedPitch(True)
    font.setPointSizeF(10.0)
    return font


class MajesticLogHighlighter(QSyntaxHighlighter):
    VISIBLE_MARGIN = 40

    def __init__(self, document: QTextDocument, editor: "CodeEditor"):
        super().__init__(document)
        self._editor = editor
        theme = QApplication.instance().property("theme") or "dark"
        tokens = theme_tokens(theme)

        self.fmt_ts      = self._fmt(tokens["faint"])
        self.fmt_warn    = self._fmt(tokens["warning"])
        self.fmt_err     = self._fmt(tokens["error"], bold=True)
        self.fmt_tag     = self._fmt(tokens["accent"])
        self.fmt_ok_txt  = self._fmt(tokens["success"])
        self.fmt_err_txt = self._fmt(tokens["error"])
        self.fmt_neutral = self._fmt(tokens["muted"])
        self.fmt_server  = self._fmt(tokens["muted"])
        self.fmt_info    = self._fmt(tokens["muted"])

        self.re_ts = QRegularExpression(r"\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}\]|\[\d{2}:\d{2}:\d{2}(?:\.\d{3})?\]")
        self.re_warn = QRegularExpression(r"\[(?:warn|warning|debug|trace)\]|\bERR_[A-Z0-9_]+\b|'(?:TIMEOUT|NETWORK|ABORTED)'")
        self.re_err = QRegularExpression(r"\[(?:Error|ERROR|Warning|WARNING)\]|\b(?:error|Error|ERROR|fatal|Fatal|FATAL|critical|Critical|CRITICAL|crashed|failed|exception)\b")
        self.re_tag = QRegularExpression(r"\[\s*\([\w.\-]+\)\s*\]|\[(?:MAJESTIC|LAUNCH|GAME|BACKUP|CRASH|DOWNLOADER|REVALIDATE|HASHMAP|REQUEST|HOSTING|AUTH|DOWNLOAD|DISKS|DISPLAY|EMAIL|EPIC|FSR|INIT|MACRO|MASTERLIST|MIGRATE|MODSLIST|PERMISSIONS|QUEUE|RGL|SECURE|SIGN_IN|SIGN_UP|STEAM|TRUSTED_DEVICES|UPDATER|WEB|CHECKFILE|CLOTHES|DC|AUTH_HISTORY|MODSCATEGORIESLIST|NEW_PASSWORD|hooks|web|net|voice|res|sync|discord|gui|js|assets|render|hooks\.pool|hooks\.ped|res\.download|js\.script)\]|\bMAJESTIC:")
        self.re_ok = QRegularExpression(r"\bsuccess:\s*true\b|\b(?:ok|success|initialized|loaded|completed)\b|\btrue\b")
        self.re_info = QRegularExpression(r"\[info\]")
        self.re_neutral = QRegularExpression(r"\b(?:false|null|undefined)\b")
        self.re_server = QRegularExpression(r"\b(?:ru\d{1,2}|eu\d|us\d|boston|detroit|chicago|dallas|san-diego|atlanta|las-vegas|los-angeles|san-francisco|washington|miami|tverskoy|memphis)\b")

    @staticmethod
    def _fmt(color: str, *, bold: bool = False) -> QTextCharFormat:
        f = QTextCharFormat()
        f.setForeground(QColor(color))
        if bold:
            f.setFontWeight(QFont.Bold)
        return f

    def highlightBlock(self, text: str) -> None:
        if not text: return

        first_visible = self._editor.firstVisibleBlock().blockNumber()
        block_number = self.currentBlock().blockNumber()
        last_visible = first_visible + self._editor.visible_line_count()
        margin = self.VISIBLE_MARGIN
        if (block_number < first_visible - margin
                or block_number > last_visible + margin * 2):
            return

        low = text.lower()

        if "[" in text:
            it = self.re_ts.globalMatch(text)
            while it.hasNext():
                m = it.next(); self.setFormat(m.capturedStart(), m.capturedLength(), self.fmt_ts)
        if "[info]" in low:
            it = self.re_info.globalMatch(text)
            while it.hasNext():
                m = it.next(); self.setFormat(m.capturedStart(), m.capturedLength(), self.fmt_info)
        if "warn" in low or "debug" in low or "trace" in low or "err_" in low or "timeout" in low or "network" in low or "aborted" in low:
            it = self.re_warn.globalMatch(text)
            while it.hasNext():
                m = it.next(); self.setFormat(m.capturedStart(), m.capturedLength(), self.fmt_warn)
        if "error" in low or "fatal" in low or "critical" in low or "crashed" in low or "failed" in low or "exception" in low or "[warning]" in low:
            it = self.re_err.globalMatch(text)
            while it.hasNext():
                m = it.next(); self.setFormat(m.capturedStart(), m.capturedLength(), self.fmt_err)
        if "[" in text or "majestic" in low:
            it = self.re_tag.globalMatch(text)
            while it.hasNext():
                m = it.next(); self.setFormat(m.capturedStart(), m.capturedLength(), self.fmt_tag)
        if "true" in low or "ok" in low or "success" in low or "loaded" in low or "initialized" in low or "completed" in low:
            it = self.re_ok.globalMatch(text)
            while it.hasNext():
                m = it.next(); self.setFormat(m.capturedStart(), m.capturedLength(), self.fmt_ok_txt)
        if "false" in low or "null" in low or "undefined" in low:
            it = self.re_neutral.globalMatch(text)
            while it.hasNext():
                m = it.next(); self.setFormat(m.capturedStart(), m.capturedLength(), self.fmt_neutral)
        it = self.re_server.globalMatch(text)
        while it.hasNext():
            m = it.next(); self.setFormat(m.capturedStart(), m.capturedLength(), self.fmt_server)


def _minimap_line_color(text: str) -> str:
    if not text:
        return "#2E3444"
    low = text.lower()
    theme = QApplication.instance().property("theme") or "dark"
    tokens = theme_tokens(theme)

    if ("err_" in low or "[error]" in low or "\"error\"" in low or "'error'" in low
            or " fatal" in low or " crashed" in low or "failed:" in low or " failed" in low):
        return tokens["error"]
    if "[warn" in low:
        return tokens["warning"]
    if "success" in low or "loaded" in low or " ok " in f" {low} ":
        return tokens["success"]
    if "majestic:" in low or "(patcher)" in low or "(client)" in low:
        return tokens["accent"]
    if "[debug]" in low or "[trace]" in low:
        return tokens["faint"]
    return tokens["muted"]


class MinimapWidget(QWidget):
    LINE_H = 3
    SIDE_MARGIN = 5

    def __init__(self, editor: "CodeEditor"):
        super().__init__(editor)
        self._editor = editor
        self.setFixedWidth(140)
        self.setCursor(Qt.ArrowCursor)
        self._dragging = False
        self._drag_offset = 0.0
        self._drag_mode = "none"
        self._drag_start_y = 0
        self._drag_start_line = 0
        self._drag_first_line = 0

        editor.updateRequest.connect(lambda *_: self.update())
        editor.verticalScrollBar().valueChanged.connect(self.update)

    def _lines_visible(self) -> int:
        return max(1, self.height() // self.LINE_H)

    def _editor_first_line(self) -> int:
        return self._editor.firstVisibleBlock().blockNumber()

    def _minimap_top_line(self) -> int:
        N = self._editor.document().blockCount()
        M = self._lines_visible()
        E = self._editor.visible_line_count()
        if N <= M or N <= E: return 0
        first = self._editor_first_line()
        ratio = first / (N - E)
        top = int(round(ratio * (N - M)))
        return max(0, min(N - M, top))

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        
        theme = QApplication.instance().property("theme") or "dark"
        tokens = theme_tokens(theme)
        painter.fillRect(self.rect(), QColor(tokens["code_bg"]))

        doc = self._editor.document()
        total = doc.blockCount()
        H = self.height()
        W = self.width()
        if total == 0 or H <= 0 or W <= 0: return

        max_len = self._editor.max_line_length
        first = self._minimap_top_line()
        last = min(total, first + self._lines_visible() + 1)

        block = doc.findBlockByNumber(first)
        y = 0
        while block.isValid() and block.blockNumber() < last and y < H:
            text = block.text()
            color = _minimap_line_color(text)
            
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            
            text_len = len(text)
            if text_len > 0:
                w = min(W - 10, max(4, int((text_len / max_len) * (W - 10))))
                painter.drawRect(5, y + 1, w, self.LINE_H - 1)

            block = block.next()
            y += self.LINE_H

        editor_first = self._editor_first_line()
        editor_vis = self._editor.visible_line_count()
        vp_top = int((editor_first - first) * self.LINE_H)
        vp_h = max(6, editor_vis * self.LINE_H)
        vp_top = max(0, min(H - vp_h, vp_top))
        
        painter.fillRect(
            QRect(0, vp_top, W, vp_h),
            QColor(255, 255, 255, 34) if theme == "dark" else QColor(0, 0, 0, 18),
        )
        painter.setPen(
            QPen(
                QColor(0, 0, 0, 70) if theme == "light" else QColor(255, 255, 255, 52),
                1,
            )
        )
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRect(0, vp_top, W - 1, max(0, vp_h - 1)))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton: return
        y = event.position().y() if hasattr(event, "position") else event.y()

        self._drag_first_line = self._minimap_top_line()
        editor_first = self._editor_first_line()
        editor_vis = self._editor.visible_line_count()
        vp_top = (editor_first - self._drag_first_line) * self.LINE_H
        vp_h = max(6, editor_vis * self.LINE_H)

        if vp_top <= y <= vp_top + vp_h:
            self._drag_mode = "fast"
            self._drag_offset = y - vp_top
            self._drag_start_y = y
            self._drag_start_line = editor_first
        else:
            self._drag_mode = "jump"
            self._drag_offset = vp_h / 2.0
            self._scroll_to(y)
            
        self._dragging = True
        self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._dragging:
            y = event.position().y() if hasattr(event, "position") else event.y()
            self._scroll_to(y)

    def mouseReleaseEvent(self, _event):
        self._dragging = False
        self._drag_mode = "none"
        self.setCursor(Qt.ArrowCursor)

    def _scroll_to(self, y: float):
        N = self._editor.document().blockCount()
        E = self._editor.visible_line_count()
        if N <= E: return
        vsb = self._editor.verticalScrollBar()

        if self._drag_mode == "fast":
            H = self.height()
            span = N - E
            travel = max(1, H - max(6, E * self.LINE_H))
            dy = y - self._drag_start_y
            delta_lines = int(dy / travel * span)
            target = self._drag_start_line + delta_lines
            target = max(0, min(span, target))
            vsb.setValue(target)
        else:
            target_pixel = y - self._drag_offset
            target_line = self._drag_first_line + int(target_pixel / self.LINE_H)
            target_line = max(0, min(N - E, target_line))
            vsb.setValue(target_line)


class LazyLogEditor(QPlainTextEdit):
    CHUNK_SIZE = 20000
    JUMP_BACK = 3000
    JUMP_AHEAD = 6000
    window_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._content = ""
        self._starts = array("Q", [0])
        self._loaded_start = 0
        self._loaded_end = 0
        self._max_line_length = 100
        self._is_loading = False

        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.NoWrap)

    @property
    def max_line_length(self) -> int:
        return self._max_line_length

    @property
    def loaded_start(self) -> int:
        return self._loaded_start

    def visible_line_count(self) -> int:
        line_height = max(1, self.fontMetrics().lineSpacing())
        return max(1, self.viewport().height() // line_height)

    def load_content(self, content: str) -> None:
        # Keep a compact line index over the same text that the analyzer searched.
        self._content = content
        starts = array("Q", [0])
        longest = 100
        for match in re.finditer("\n", content):
            longest = max(longest, match.start() - starts[-1])
            starts.append(match.end())
        self._starts = starts
        self._max_line_length = max(longest, len(content) - starts[-1])
        self._replace_window(0, min(len(starts), self.CHUNK_SIZE))

    def _line_text(self, start: int, end: int) -> str:
        stop = self._starts[end] - 1 if end < len(self._starts) else len(self._content)
        return self._content[self._starts[start]:stop]

    def _replace_window(self, start: int, end: int) -> None:
        self._is_loading = True
        try:
            self._loaded_start = start
            self._loaded_end = end
            self.setPlainText(self._line_text(start, end))
        finally:
            self._is_loading = False
        self.window_changed.emit()

    def _file_offset(self, position: int) -> int:
        # QTextCursor offsets count UTF-16 code units. Python indexes code points.
        block = self.document().findBlock(position)
        units = position - block.position()
        prefix = block.text().encode("utf-16-le")[:2 * units]
        return self._starts[self._loaded_start + block.blockNumber()] + len(prefix.decode("utf-16-le", "ignore"))

    def _editor_offset(self, offset: int) -> int | None:
        line = bisect_right(self._starts, offset) - 1
        if not self._loaded_start <= line < self._loaded_end:
            return None
        block = self.document().findBlockByNumber(line - self._loaded_start)
        prefix = self._content[self._starts[line]:offset]
        return block.position() + len(prefix.encode("utf-16-le")) // 2

    def range_cursor(self, start: int, end: int) -> QTextCursor | None:
        first, last = self._editor_offset(start), self._editor_offset(end)
        if first is None or last is None:
            return None
        cursor = QTextCursor(self.document())
        cursor.setPosition(first)
        cursor.setPosition(last, QTextCursor.KeepAnchor)
        return cursor

    def select_range(self, start: int, end: int) -> None:
        start = min(len(self._content), max(0, start))
        end = min(len(self._content), max(start, end))
        cursor = self.range_cursor(start, end)
        if cursor is None:
            first = bisect_right(self._starts, start) - 1
            last = bisect_right(self._starts, end) - 1
            self._replace_window(max(0, first - self.JUMP_BACK),
                                 min(len(self._starts), last + self.JUMP_AHEAD))
            cursor = self.range_cursor(start, end)
        self.setTextCursor(cursor)
        self.centerCursor()

    def find_in_log(self, text: str, *, backward: bool, case_sensitive: bool) -> bool:
        cursor = self.textCursor()
        offset = self._file_offset(cursor.selectionStart() if backward else cursor.selectionEnd())
        pattern = re.compile(re.escape(text), 0 if case_sensitive else re.IGNORECASE)
        if backward:
            match = self._previous_match(pattern, offset)
            if match is None:
                match = self._previous_match(pattern, len(self._content))
        else:
            match = pattern.search(self._content, offset) or pattern.search(self._content)
        if match is None:
            return False
        self.select_range(*match.span())
        return True

    def _previous_match(self, pattern: re.Pattern, end: int) -> re.Match | None:
        # Search chunks from the end without collecting matches for the entire log.
        while end:
            line = bisect_right(self._starts, end - 1) - 1
            start = self._starts[max(0, line - 1023)]
            last = None
            for match in pattern.finditer(self._content, start, end):
                last = match
            if last is not None:
                return last
            end = start
        return None

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.SelectAll):
            self.selectAll()
        elif event.matches(QKeySequence.MoveToEndOfDocument):
            self.select_range(len(self._content), len(self._content))
        elif event.matches(QKeySequence.MoveToStartOfDocument):
            self.select_range(0, 0)
        else:
            super().keyPressEvent(event)

    def selectAll(self):
        if self._loaded_start or self._loaded_end < len(self._starts):
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                self._replace_window(0, len(self._starts))
            finally:
                QApplication.restoreOverrideCursor()
        super().selectAll()

    def contextMenuEvent(self, event):
        menu = self.createStandardContextMenu(event.pos())
        for action in menu.actions():
            if action.objectName() == "select-all":
                # The native action calls the C++ slot, bypassing selectAll above.
                replacement = menu.addAction(action.text(), self.selectAll)
                replacement.setEnabled(bool(self._content))
                menu.insertAction(action, replacement)
                menu.removeAction(action)
                break
        menu.exec(event.globalPos())
        menu.deleteLater()

    def _append_lines(self) -> None:
        end = min(len(self._starts), self._loaded_end + self.CHUNK_SIZE)
        if end == self._loaded_end:
            return
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        current = self.textCursor()
        position, anchor = current.position(), current.anchor()
        touches_end = current.selectionEnd() == cursor.position()
        cursor.insertText("\n" + self._line_text(self._loaded_end, end))
        self._loaded_end = end
        # A cursor at the exact chunk boundary follows inserted text by default.
        # Keep the caret and selection out of the newly appended lines.
        if touches_end:
            current.setPosition(anchor)
            current.setPosition(position, QTextCursor.KeepAnchor)
            self.setTextCursor(current)

    def _prepend_lines(self) -> None:
        start = max(0, self._loaded_start - self.CHUNK_SIZE)
        if start == self._loaded_start:
            return
        added = self._loaded_start - start
        scrollbar = self.verticalScrollBar()
        old_value = scrollbar.value()
        cursor = QTextCursor(self.document())
        cursor.insertText(self._line_text(start, self._loaded_start) + "\n")
        self._loaded_start = start
        scrollbar.setValue(old_value + added)

    def _on_scroll(self, value: int) -> None:
        if self._is_loading:
            return

        scrollbar = self.verticalScrollBar()
        self._is_loading = True
        try:
            if value >= scrollbar.maximum() - 100 and self._loaded_end < len(self._starts):
                # Stay at this boundary, otherwise a single scroll can skip a whole chunk.
                self._append_lines()
                scrollbar.setValue(value)
            elif value <= 100 and self._loaded_start > 0:
                self._prepend_lines()
            else:
                return
        finally:
            self._is_loading = False
        self.window_changed.emit()


class _LineNumberArea(QWidget):
    def __init__(self, editor: "CodeEditor"):
        super().__init__(editor)
        self._editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self._editor.line_number_area_width(), 0)

    def paintEvent(self, event):
        self._editor.line_number_area_paint_event(event)


class CodeEditor(LazyLogEditor):
    visible_area_changed = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._line_number_area = _LineNumberArea(self)
        self._minimap = MinimapWidget(self)
        self._minimap_enabled = True

        self.blockCountChanged.connect(self._update_margins)
        self.updateRequest.connect(self._on_update_request)
        self._update_margins(0)

    def set_minimap_enabled(self, enabled: bool) -> None:
        if enabled == self._minimap_enabled: return
        self._minimap_enabled = enabled
        self._minimap.setVisible(enabled)
        self._update_margins(0)

    def line_number_area_width(self) -> int:
        digits = max(3, len(str(len(self._starts))))
        return 14 + self.fontMetrics().horizontalAdvance("9") * digits

    def _update_margins(self, _):
        right = self._minimap.width() if self._minimap_enabled else 0
        self.setViewportMargins(self.line_number_area_width(), 0, right, 0)

    def _on_update_request(self, rect: QRect, dy: int):
        if dy:
            self._line_number_area.scroll(0, dy)
        else:
            self._line_number_area.update(0, rect.y(), self._line_number_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_margins(0)
        if self._minimap_enabled:
            self._minimap.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_number_area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height()))
        if self._minimap_enabled:
            mw = self._minimap.width()
            self._minimap.setGeometry(QRect(cr.right() - mw + 1, cr.top(), mw, cr.height()))
        self.visible_area_changed.emit()

    def line_number_area_paint_event(self, event):
        painter = QPainter(self._line_number_area)
        theme = QApplication.instance().property("theme") or "dark"
        tokens = theme_tokens(theme)

        painter.fillRect(event.rect(), QColor(tokens["code_bg"]))
        text_color = tokens["faint"]
        block = self.firstVisibleBlock()
        block_number = block.blockNumber() + self._loaded_start
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        bottom = top + self.blockBoundingRect(block).height()
        height = self.fontMetrics().height()
        width = self._line_number_area.width() - 8
        painter.setPen(QColor(text_color))
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.drawText(0, int(top), width, height, Qt.AlignRight | Qt.AlignVCenter, str(block_number + 1))
            block = block.next()
            top = bottom
            bottom = top + self.blockBoundingRect(block).height()
            block_number += 1


class _FindBar(QWidget):
    def __init__(self, editor: CodeEditor, dialog: "FileViewerWindow"):
        super().__init__(dialog)
        self.setObjectName("FindBar")
        self.editor = editor
        self.dialog = dialog
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"])
        lay.setSpacing(SPACE["sm"])
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Найти…")
        self.edit.textChanged.connect(self._query_changed)
        self.case_cb = QCheckBox("Aa")
        self.case_cb.toggled.connect(self._query_changed)
        self.info = QLabel("")
        self.info.setObjectName("DetailMeta")
        self.info.setMinimumWidth(80)
        self.btn_prev = QPushButton("◀")
        self.btn_prev.setObjectName("Ghost")
        self.btn_prev.setFixedWidth(34)
        self.btn_prev.clicked.connect(self.find_prev)
        self.btn_next = QPushButton("▶")
        self.btn_next.setObjectName("Ghost")
        self.btn_next.setFixedWidth(34)
        self.btn_next.clicked.connect(self.find_next)
        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("Ghost")
        self.btn_close.setFixedWidth(34)
        self.btn_close.clicked.connect(self.hide_bar)
        lay.addWidget(QLabel("Поиск:"))
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.case_cb)
        lay.addWidget(self.info)
        lay.addWidget(self.btn_prev)
        lay.addWidget(self.btn_next)
        lay.addWidget(self.btn_close)
        self.edit.installEventFilter(self)
        QShortcut(QKeySequence("Escape"), self, context=Qt.WidgetWithChildrenShortcut, activated=self.hide_bar)

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() == event.Type.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if event.modifiers() & Qt.ShiftModifier:
                    self.find_prev()
                else:
                    self.find_next()
                return True
        return super().eventFilter(obj, event)

    def open_bar(self, initial_text: str = ""):
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            sel = cursor.selectedText()
            if sel and "\u2029" not in sel: initial_text = sel
        if initial_text:
            self.edit.setText(initial_text)
        self.edit.selectAll()
        self.show()
        self.edit.setFocus()
        self._refresh_highlight()

    def hide_bar(self):
        self.hide()
        self.dialog.set_find_selections([])
        self.editor.setFocus()

    def _query_changed(self):
        self.info.clear()
        self._refresh_highlight()

    def find_next(self): self._search(backward=False)
    def find_prev(self): self._search(backward=True)

    def _search(self, backward: bool):
        text = self.edit.text()
        if not text:
            self.dialog.set_find_selections([])
            self.info.setText("")
            return
        found = self.editor.find_in_log(text, backward=backward, case_sensitive=self.case_cb.isChecked())
        self.info.setText("" if found else "Не найдено")
        self._refresh_highlight()

    def _refresh_highlight(self):
        text = self.edit.text()
        if not text or self.isHidden():
            self.dialog.set_find_selections([])
            return
        sels = []
        flags = QTextDocument.FindFlags()
        if self.case_cb.isChecked():
            flags |= QTextDocument.FindCaseSensitively
        doc = self.editor.document()
        first = self.editor.firstVisibleBlock()
        last = first.blockNumber() + self.editor.visible_line_count() + 2
        cursor = QTextCursor(first)
        fmt = QTextCharFormat()
        tokens = theme_tokens(QApplication.instance().property("theme") or "dark")
        fmt.setBackground(QColor(tokens["code_selection_bg"]))
        fmt.setForeground(QColor(tokens["code_selection_text"]))
        # Highlight only the viewport. A common character can occur millions of times.
        while len(sels) < 1000:
            found = doc.find(text, cursor, flags)
            if found.isNull() or found.blockNumber() > last:
                break
            sel = QTextEdit.ExtraSelection()
            sel.cursor = found
            sel.format = fmt
            sels.append(sel)
            cursor = found
        self.dialog.set_find_selections(sels)


class FileViewerWindow(QMainWindow):
    closed = Signal()

    def __init__(self, file_name: str, content: str, pos: int, length: int,
                 on_create_rule: Optional[Callable[[str], None]] = None):
        super().__init__()
        self.setWindowTitle(f"Просмотр: {file_name}")
        self.resize(1200, 800)
        self.setMinimumSize(900, 620)
        self.setWindowIcon(QApplication.instance().windowIcon())
        self._on_create_rule = on_create_rule

        central = QWidget()
        central.setObjectName("ContentArea")
        self.setCentralWidget(central)

        v = QVBoxLayout(central)
        v.setContentsMargins(
            SPACE["xl"], SPACE["lg"] + 2, SPACE["xl"], SPACE["lg"]
        )
        v.setSpacing(SPACE["md"])

        header = card_frame()
        head = QHBoxLayout(header)
        head.setContentsMargins(SPACE["lg"], SPACE["md"], SPACE["lg"], SPACE["md"])
        head.setSpacing(SPACE["lg"])

        file_box = QVBoxLayout()
        file_box.setContentsMargins(0, 0, 0, 0)
        file_box.setSpacing(1)
        file_box.addWidget(section_label("Файл"))
        fname = QLabel(file_name)
        fname.setObjectName("DetailTitle")
        fname.setWordWrap(True)
        file_box.addWidget(fname)
        head.addLayout(file_box, 1)

        self.pos_label = QLabel()
        self.pos_label.setObjectName("StatCaption")
        head.addWidget(self.pos_label, 0, Qt.AlignTop)

        self.chk_minimap = QCheckBox("Миникарта")
        self.chk_minimap.setChecked(True)
        head.addWidget(self.chk_minimap, 0, Qt.AlignVCenter)
        v.addWidget(header)

        self.editor = CodeEditor()
        self.editor.setObjectName("FileViewerText")
        self.editor.setFont(_pick_mono_font())
        self.editor.setUndoRedoEnabled(False)
        self.chk_minimap.toggled.connect(self.editor.set_minimap_enabled)

        editor_card = card_frame()
        ec = QVBoxLayout(editor_card)
        ec.setContentsMargins(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"])
        ec.addWidget(self.editor)
        v.addWidget(editor_card, 1)

        self._highlighter = None
        self._highlight_timer = QTimer(self)
        self._highlight_timer.setSingleShot(True)
        self._highlight_timer.setInterval(60)
        self._highlight_timer.timeout.connect(self._refresh_visible_highlight)
        self.editor.verticalScrollBar().valueChanged.connect(
            lambda *_: self._highlight_timer.start()
        )
        self.editor.visible_area_changed.connect(self._highlight_timer.start)

        self.find_bar = _FindBar(self.editor, self)
        self.find_bar.hide()
        v.insertWidget(1, self.find_bar)

        footer = card_frame()
        fv = QVBoxLayout(footer)
        fv.setContentsMargins(SPACE["lg"], SPACE["md"], SPACE["lg"], SPACE["md"])
        fv.setSpacing(SPACE["sm"])

        bb = QDialogButtonBox()
        btn_find = bb.addButton("Найти (Ctrl+F)", QDialogButtonBox.ActionRole)
        btn_find.setObjectName("Ghost")
        btn_find.clicked.connect(self._open_find_bar)

        self.btn_jump = bb.addButton("Перейти к сигнатуре", QDialogButtonBox.ActionRole)
        self.btn_jump.setObjectName("Ghost")
        self.btn_jump.clicked.connect(self._jump)

        if on_create_rule is not None:
            btn_new = bb.addButton("Создать правило из выделения", QDialogButtonBox.ActionRole)
            btn_new.setObjectName("Primary")
            btn_new.clicked.connect(self._create_rule_from_selection)

        btn_close = bb.addButton("Закрыть", QDialogButtonBox.RejectRole)
        btn_close.setObjectName("Ghost")
        bb.rejected.connect(self.close)

        info_text = "Ctrl+F — поиск, F3/Shift+F3 — вперёд/назад."
        if on_create_rule is not None:
            info_text += " Выделите нужный фрагмент и нажмите «Создать правило из выделения»."
        info = QLabel(info_text)
        info.setObjectName("DetailMeta")
        info.setWordWrap(True)
        fv.addWidget(info)
        fv.addWidget(bb)
        v.addWidget(footer)

        QShortcut(QKeySequence("Ctrl+F"), self, context=Qt.WindowShortcut, activated=self._open_find_bar)
        QShortcut(QKeySequence("F3"), self, context=Qt.WindowShortcut, activated=self.find_bar.find_next)
        QShortcut(QKeySequence("Shift+F3"), self, context=Qt.WindowShortcut, activated=self.find_bar.find_prev)

        self._base_selections: list[QTextEdit.ExtraSelection] = []
        self._find_selections: list[QTextEdit.ExtraSelection] = []

        self.editor.window_changed.connect(self._refresh_selections)
        self.set_content(content, pos, length)

    def set_content(self, content: str, pos: int = 0, length: int = 0):
        self._signature = (pos, pos + length) if length > 0 else None
        self.pos_label.setText(f"ПОЗИЦИЯ {pos}" if self._signature else "")
        self.btn_jump.setEnabled(self._signature is not None)
        self.find_bar.info.clear()
        if content is not self.editor._content or not self.editor._loaded_end:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                self.editor.load_content(content)
            finally:
                QApplication.restoreOverrideCursor()
        if self._signature:
            self._jump()
        else:
            self.editor.select_range(0, 0)
            self._refresh_selections()

    def _attach_highlighter(self):
        if self._highlighter is None:
            self._highlighter = MajesticLogHighlighter(
                self.editor.document(), self.editor
            )
            self._highlight_timer.start()

    def _refresh_visible_highlight(self):
        if self.find_bar.isVisible():
            self.find_bar._refresh_highlight()
        if self._highlighter is None:
            return
        block = self.editor.firstVisibleBlock()
        count = (self.editor.visible_line_count()
                 + MajesticLogHighlighter.VISIBLE_MARGIN)
        for _ in range(count):
            if not block.isValid():
                break
            self._highlighter.rehighlightBlock(block)
            block = block.next()
        self.editor.viewport().update()

    def set_find_selections(self, sels: list[QTextEdit.ExtraSelection]):
        self._find_selections = sels
        self._apply_extra_selections()

    def _apply_extra_selections(self):
        self.editor.setExtraSelections(self._base_selections + self._find_selections)

    def _open_find_bar(self):
        self.find_bar.open_bar()

    def _refresh_selections(self):
        self._base_selections = []
        if self._signature:
            cursor = self.editor.range_cursor(*self._signature)
            if cursor is not None:
                sel = QTextEdit.ExtraSelection()
                sel.cursor = cursor
                tokens = theme_tokens(QApplication.instance().property("theme") or "dark")
                sel.format.setBackground(QColor(tokens["code_selection_bg"]))
                sel.format.setForeground(QColor(tokens["code_selection_text"]))
                self._base_selections.append(sel)
        self.find_bar._refresh_highlight()

    def _jump(self):
        if self._signature is None:
            return
        self.editor.select_range(*self._signature)
        self._refresh_selections()
        self._highlight_timer.start()
        self.editor.setFocus()

    def _create_rule_from_selection(self):
        if not self._on_create_rule: return
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText().replace("\u2029", "\n")
        else:
            cursor.select(QTextCursor.LineUnderCursor)
            text = cursor.selectedText().replace("\u2029", "\n")
        text = text.strip()
        if not text:
            QMessageBox.information(self, "Пусто", "Нечего выделять.")
            return
        self._on_create_rule(text)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() != QEvent.StyleChange:
            return
        if getattr(self, "_highlighter", None) is not None:
            self._highlighter.setDocument(None)
            self._highlighter.deleteLater()
            self._highlighter = None
            self._attach_highlighter()
        if getattr(self, "editor", None) is not None:
            self.editor._minimap.update()
        if hasattr(self, "_signature"):
            self._refresh_selections()

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_title_bar(self)
        if self.editor.textCursor().hasSelection():
            self.editor.centerCursor()
        QTimer.singleShot(300, self, self._attach_highlighter)

    def closeEvent(self, event):
        super().closeEvent(event)
        if event.isAccepted():
            self.closed.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.find_bar.isVisible():
            self.find_bar.hide_bar()
            return
        super().keyPressEvent(event)
