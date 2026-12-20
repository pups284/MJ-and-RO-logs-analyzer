import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from majestic_log_analyzer.gta_photos import PhotoRow
from majestic_log_analyzer.models import Rule
from majestic_log_analyzer.ui.analyze_tab import AnalyzeTab
from majestic_log_analyzer.ui.file_viewer import FileViewerWindow
from majestic_log_analyzer.ui.photos_tab import Photo, PhotosTab


class ViewerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def tearDown(self):
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def viewer(self, text, pos=0, length=0):
        window = FileViewerWindow("main.log", text, pos, length)
        window.show()
        self.addCleanup(window.close)
        self.qt.processEvents()
        return window

    def test_search_across_unloaded_ranges_in_both_directions(self):
        text = "Start\n" + "line\n" * 25000 + "🙂 Ошибка\n" + "line\n" * 15000 + "ошибка\n"
        window = self.viewer(text, 0, 5)
        editor, bar = window.editor, window.find_bar
        self.assertEqual(editor.textCursor().selectedText(), "Start")
        bar.open_bar()
        bar.edit.setText("ошибка")
        QTest.keyClick(bar.edit, Qt.Key_Return)
        self.assertEqual(editor.textCursor().selectedText(), "Ошибка")
        self.assertEqual(editor.loaded_start + editor.textCursor().blockNumber(), 25001)
        bar.find_next()
        self.assertEqual(editor.textCursor().selectedText(), "ошибка")
        QTest.keyClick(bar.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.assertEqual(editor.textCursor().selectedText(), "Ошибка")
        bar.find_prev()
        self.assertEqual(editor.textCursor().selectedText(), "ошибка")
        bar.case_cb.setChecked(True)
        bar.find_next()
        self.assertEqual(editor.textCursor().selectedText(), "ошибка")
        bar.edit.setText("absent")
        bar.find_prev()
        self.assertEqual(bar.info.text(), "Не найдено")
        self.assertEqual(editor.textCursor().selectedText(), "ошибка")
        bar.edit.clear()
        self.assertFalse(bar.info.text())
        window.btn_jump.click()
        self.assertEqual(editor.textCursor().selectedText(), "Start")
        QTest.keyClick(editor, Qt.Key_End, Qt.ControlModifier)
        self.assertEqual(editor.loaded_start + editor.textCursor().blockNumber(), text.count("\n"))
        QTest.keyClick(editor, Qt.Key_Home, Qt.ControlModifier)
        self.assertEqual(editor.loaded_start + editor.textCursor().blockNumber(), 0)

    def test_retargeted_viewer_selects_unicode_and_returns_to_new_signature(self):
        text = "first\n🙂 prefix 🙂вторая\nthird"
        window = self.viewer(text, 0, 5)
        pos = text.index("🙂вторая")
        window.set_content(text, pos, len("🙂вторая"))
        window.editor.select_range(0, 0)
        window.btn_jump.click()
        self.assertIn(str(pos), window.pos_label.text())
        self.assertEqual(window.editor.textCursor().selectedText(), "🙂вторая")
        window.set_content("другой файл")
        self.assertFalse(window.btn_jump.isEnabled())
        self.assertFalse(window.editor.extraSelections())
        self.assertFalse(window.editor.textCursor().hasSelection())

    def test_scroll_does_not_skip_the_next_twenty_thousand_lines(self):
        window = self.viewer("line\n" * 48000)
        editor = window.editor
        bar = editor.verticalScrollBar()
        before = bar.maximum()
        bar.setValue(before)
        self.qt.processEvents()
        self.assertGreater(bar.maximum(), before)
        self.assertLessEqual(abs(bar.value() - before), 1)
        window.find_bar.open_bar("i")
        self.assertLess(len(window.editor.extraSelections()), 200)

    def test_selection_at_chunk_end_does_not_expand_on_load(self):
        text = "line\n" * 19999 + "MARK\n" + "line\n" * 25000
        window = self.viewer(text)
        editor = window.editor
        window.find_bar.open_bar("MARK")
        window.find_bar.find_next()
        self.assertEqual(editor.textCursor().selectedText(), "MARK")
        QTest.keyClick(editor, Qt.Key_A, Qt.ControlModifier)
        self.assertEqual(editor.textCursor().selectedText().replace("\u2029", "\n"), text)

    def test_reanalysis_and_reopening_same_named_attachments(self):
        app = SimpleNamespace(files=[], rules=[Rule("r", "r", log_type="main", all_of=["hit"])],
                              notes=[], findings=[], current_theme="dark", update_status=lambda: None)
        tab = AnalyzeTab(app)
        self.addCleanup(tab.close_all_viewers)
        with TemporaryDirectory() as folder:
            first = Path(folder) / "main.log"
            other = Path(folder) / ("bridge_" + "e" * 32 + "_main.log")
            first.write_bytes("hit 1\r\n\r\n".encode("utf-16"))
            other.write_bytes("hit 2".encode("utf-8-sig"))
            tab.add_files([str(first), str(other)])
            tab.run_analysis()
            self.assertEqual([f.content for f in app.files], ["hit 1\n\n", "hit 2"])
            self.assertEqual([f.file_name for f in app.findings], ["main.log", "main (2).log"])
            tab._open_finding(tab.table.model().index(0, 1))
            self.assertEqual(tab._viewer_windows["main (2).log"].editor.toPlainText(), "hit 2")
            tab._open_file_in_editor(app.files[0])
            viewer = tab._viewer_windows["main.log"]
            first.write_bytes("обновлённый лог".encode())
            tab.add_files([str(first)])
            self.assertEqual(len(app.files), 2)
            self.assertEqual(viewer.editor.toPlainText(), "обновлённый лог")
            viewer.close()
            tab._open_file_in_editor(app.files[0])
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.assertIn("main.log", tab._viewer_windows)
            tab.clear_files()
            self.assertFalse(tab._viewer_windows)

    def test_preview_clear_pending_error_and_duplicate_mark_states(self):
        tab = PhotosTab(None)
        self.assertFalse(tab.copy.isEnabled())

        def image(color):
            img = QImage(150, 100, QImage.Format_RGB32)
            img.fill(color)
            return img

        def row(name, y):
            return PhotoRow(name, name, (15, y, 80, 10), None)

        first = Photo("first", [row("reshade.log8", 10)], folder="root", image=image(Qt.red))
        second = Photo("second", folder="root", image=image(Qt.green))
        tab.photos.extend([first, second])
        tab.files.addItems(["first", "second"])
        tab.files.setCurrentRow(0)
        self.assertTrue(tab.copy.isEnabled())
        tab.files.setCurrentRow(1)
        self.assertEqual(tab.preview.image.pixelColor(0, 0), Qt.green)
        self.assertFalse(tab.copy.isEnabled())
        rows = [row("reshade.log8", 10), row("reshade.log7", 30)]
        tab._finished(second, Photo("second", rows))
        self.assertEqual(tab.findings.item(0).checkState(), Qt.Unchecked)
        self.assertEqual(tab.findings.item(1).checkState(), Qt.Checked)
        tab.findings.item(0).setCheckState(Qt.Checked)
        tab.files.setCurrentRow(0)
        tab.files.setCurrentRow(1)
        self.assertEqual(tab.findings.item(0).checkState(), Qt.Checked)
        tab._finished(second, Photo("second", error="failed"))
        self.assertFalse(tab.copy.isEnabled())
        tab._clear()
        self.assertTrue(tab.preview.image.isNull())
        self.assertFalse(tab.copy.isEnabled())
