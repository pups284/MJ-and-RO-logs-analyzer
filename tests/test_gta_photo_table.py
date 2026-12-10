import unittest

from majestic_log_analyzer.gta_photos import (
    ExplorerTable, check_rows, detect_folder, explorer_table, merge_rows, read_rows, recover_sizes,
    size_crop,
)


def word(text, x, y, width=None):
    return {"text": text, "x": x, "y": y, "w": width or len(text) * 5, "h": 10}


def marked(rows):
    return {finding.row.key for finding in check_rows(rows, detect_folder(rows)) if finding.mark}


class ExplorerTableTests(unittest.TestCase):
    def test_update_sizes_stay_in_their_column_and_row(self):
        words = [
            word("common", 95, 10), word("update", 420, 10),
            word("Name", 90, 50), word("Date", 270, 50), word("Type", 390, 50), word("Size", 490, 50),
            word("x64", 100, 80), word("Folder", 390, 80),
            word("update", 100, 108), word("25.11.2026", 270, 108), word('"RPF"', 400, 108),
            word("1", 500, 108), word("700090", 510, 108), word("KB", 545, 108),
            word("update2", 100, 136), word("06.12.2026", 270, 136), word('"RPF"', 400, 136),
            word("6", 480, 136), word("491", 505, 136), word("936", 525, 136), word("KB", 545, 136),
            word("settings.xml", 25, 136), word("1 KB", 695, 136),
        ]
        table = explorer_table([(words, 1, 1)], 800, [])
        self.assertIsNotNone(table)
        rows = read_rows(words, table=table)
        self.assertEqual([(row.key, row.size_kb) for row in rows],
                         [("x64", None), ("update.rpf", 1700090), ("update2.rpf", 491936)])
        self.assertEqual(marked(rows), {"update.rpf"})

    def test_cropped_table_uses_the_dates_and_sizes_as_column_anchors(self):
        words = [
            word("d3dcompiler_46.dll", 100, 20), word("07.12.2026", 280, 20),
            word("DLL", 410, 20), word("3 783 KB", 525, 20, 45),
            word("d3dcompiler_46e.dll", 100, 48), word("04.03.2024", 280, 48),
            word("DLL", 410, 48), word("3 783 KB", 525, 48, 45),
            word("black", 100, 76), word("04.08.2024", 280, 76),
            word('"PNG"', 410, 76), word("2 775 KB", 525, 76, 45),
            word("x64a", 100, 104), word("07.12.2026", 280, 104),
            word('"RPF"', 410, 104), word("47 566 KB", 515, 104, 55),
            word("NativeTrainer.asl", 100, 132), word("07.12.2026", 280, 132),
            word('"ASI"', 410, 132), word("212 KB", 535, 132, 35),
            word("ReShade", 100, 160), word("07.12.2026", 280, 160),
            word('"LOGA"', 410, 160), word("3 KB", 550, 160, 20),
        ]
        table = explorer_table([(words, 1, 1)], 800, [])
        self.assertIsNotNone(table)
        rows = read_rows(words, table=table)
        self.assertEqual(marked(rows), {"d3dcompiler_46e.dll", "black", "nativetrainer.asi", "reshade.log4"})

    def test_row_slope_and_missing_name_do_not_shift_metadata_to_another_file(self):
        table = ExplorerTable(100, 260, 380, 480, 585, 15, 10, .03)
        words = [
            word("update.rpf", 100, 32), word("25.11.2026", 270, 37),
            word("1 700 090 KB", 500, 44),
            word("06.12.2026", 270, 52), word("333 KB", 500, 58),
            word("update2.rpf", 100, 62), word("06.12.2026", 270, 67),
            word("491 936 KB", 500, 74),
        ]
        rows = read_rows(words, table=table)
        self.assertEqual([row.size_kb for row in rows], [1700090, 491936])

    def test_size_recovery_ignores_the_type_and_next_column(self):
        table = ExplorerTable(100, 260, 380, 480, 585, 15, 10)
        rows = read_rows([word("update2.rpf", 100, 32)], table=table)
        cells = [word("6", 467, 32), word("491", 500, 32), word("936", 520, 32), word("KB", 540, 32),
                 word("1 KB", 640, 32)]
        recovered = recover_sizes(rows, [(cells, 1, 1)], 260, table=table)
        self.assertEqual(recovered[0].size_kb, 491936)

    def test_reference_value_does_not_override_a_conflicting_reading(self):
        table = ExplorerTable(100, 260, 380, 480, 585, 15, 10)
        name = word("update.rpf", 100, 32)
        first = read_rows([name, word("1 966 986 KB", 500, 32)], table=table)
        second = read_rows([name, word("1 700 090 KB", 500, 32)], table=table)
        row, = merge_rows(first, second)
        self.assertIsNone(row.size_kb)
        self.assertEqual(row.size_conflicts, (1700090, 1966986))

        # A focused reading may confirm one candidate without erasing the other.
        cell = [word("1 700 090 KB", 500, 32)]
        updated = recover_sizes([row], [(cell, 1, 1)], 260, table=table, isolated=True)
        finding, = check_rows(updated, "update")
        self.assertFalse(finding.mark)
        self.assertIn("1 700 090 КБ / 1 966 986 КБ", finding.reason)

    def test_focused_size_crop_only_includes_the_disputed_cell(self):
        table = ExplorerTable(100, 260, 380, 480, 585, 15, 10)
        words = [
            word("update.rpf", 100, 32), word("1 700 090 KB", 500, 32),
            word("update2.rpf", 100, 60), word("491 936 KB", 500, 60),
        ]
        update, update2 = read_rows(words, table=table)
        x, y, width, height = size_crop(update, [], 260, 800, 200, table=table)
        self.assertEqual((x, x + width), (480, 585))
        self.assertLess(y + height, 60)
        self.assertIsNone(size_crop(update2, [], 260, 800, 200, table=table))

    def test_isolated_reads_with_disagreement_leave_the_unread_archive_unmarked(self):
        table = ExplorerTable(100, 260, 380, 480, 585, 15, 10)
        rows = read_rows([word("common.rpf", 100, 32)], table=table)
        scans = [([word(value, 500, 32)], 1, 1) for value in ("27 056 KB", "27 058 KB")]
        recovered = recover_sizes(rows, scans, 260, table=table, isolated=True)
        finding, = check_rows(recovered, "root")
        self.assertFalse(finding.mark)
        self.assertIn("27 056 КБ / 27 058 КБ", finding.reason)


if __name__ == "__main__":
    unittest.main()
