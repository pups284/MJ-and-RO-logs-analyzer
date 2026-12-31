import unittest

from majestic_log_analyzer.gta_photos import (
    ExplorerTable, check_rows, detect_folder, explorer_table, merge_rows, read_rows, recover_sizes,
    explorer_list_columns, explorer_tile_grid, keep_name_column, read_tile_rows, repair_names, size_crop,
)


def word(text, x, y, width=None):
    return {"text": text, "x": x, "y": y, "w": width or len(text) * 5, "h": 10}


def marked(rows):
    return {finding.row.key for finding in check_rows(rows, detect_folder(rows)) if finding.mark}


class ExplorerTableTests(unittest.TestCase):
    def test_explorer_list_checks_every_column_on_the_same_row(self):
        names = [
            ("BattlEye", "enbseries", "shaderinput"),
            ("update", "x64", "Redistributables"),
            ("GTA5.exe", "GTAVLauncher.exe", "opusenc.dll"),
            ("dinput8.dll", "enbseries.ini", "OpenIV.asi"),
        ]
        words = [word(name, 100 + 180 * x, 20 + 24 * y)
                 for y, line in enumerate(names) for x, name in enumerate(line)]
        tables = explorer_list_columns([(words, 1, 1)])
        self.assertEqual(len(tables), 3)
        self.assertIsNone(explorer_tile_grid([(words, 1, 1)], tables))
        rows = [row for table in tables for row in read_rows(words, table=table)]
        self.assertEqual(len(rows), 12)
        self.assertEqual(marked(rows), {"dinput8.dll", "enbseries", "shaderinput",
                                        "enbseries.ini", "openiv.asi"})

    def test_explorer_tiles_read_only_filenames_and_attach_details(self):
        names = [
            ("BattlEye", "mods", "x64"),
            ("common.rpf", "dinput8.dll", "bink2w64.dll"),
            ("x64a.rpf", "GTA5.exe", "OpenIV.asi"),
            ("GTAVLauncher.exe", "libcurl.dll", "x64b.rpf"),
        ]
        words = [word(name, 100 + 180 * x, 20 + 56 * y)
                 for y, line in enumerate(names) for x, name in enumerate(line)]
        words.extend([
            word('"RPF"', 100, 92), word("27 056 КБ", 100, 108),
            word("1.0.0.1", 280, 92), word("GTA V asi plugin loader", 280, 108),
            word("1.999.4.0", 460, 92), word("RAD Video Tools", 460, 108),
            word("Grand Theft Auto V", 280, 148), word("Rockstar Games", 280, 164),
            word('"RPF"', 100, 148), word("981 МБ", 100, 164),
            word('"RPF"', 460, 260), word("1,59 ГБ", 460, 276),  # Missing filename.
        ])
        scan = (words, 1, 1)
        columns = explorer_list_columns([scan])
        self.assertEqual(len(columns), 3)
        grid = explorer_tile_grid([scan], columns)
        self.assertIsNotNone(grid)
        rows = [row for column in columns for row in read_tile_rows(*scan, column=column, grid=grid)]
        self.assertEqual(len(rows), 12)
        self.assertEqual(marked(rows), {"mods", "dinput8.dll", "openiv.asi"})
        self.assertEqual(next(row.size_kb for row in rows if row.key == "common.rpf"), 27056)

    def test_ukrainian_headers_and_stock_names_with_ocr_damage(self):
        words = [
            word("Ім’я", 100, 8), word("Дата", 280, 8), word("Тип", 420, 8), word("Розмір", 540, 8),
            word("version.tn", 100, 32), word("Файл TXT", 420, 32),
            word("GFSDK_TXAA AlphaRes01ve.win64.d11", 100, 56),
            word("GTA5.exe", 100, 80), word("PlayGTAV.exe", 100, 104),
            word("version.tn", 100, 128), word("Файл TN", 420, 128),
            word("ReShade", 100, 152), word("Файл LOG7", 420, 152),
            word("ReShade", 100, 176), word("LOG6 File", 420, 176),
        ]
        table = explorer_table([(words, 1, 1)], 700, [])
        self.assertIsNotNone(table)
        rows = read_rows(words, table=table)
        self.assertEqual([row.key for row in rows], [
            "version", "gfsdk_txaa_alpharesolve.win64.dll", "gta5", "playgtav",
            "version.tn", "reshade.log7", "reshade.log6",
        ])

    def test_first_rows_without_dates_survive_table_and_name_only_crops(self):
        names = ["ReShade.log7", "R&ade.joø", "ReShade,log5", "ReShade.log4",
                 "ReShadeJog3", "ReShadeJ092", "ReShade.log1", "ReShade.log",
                 "PlayGTAV.exe", "opus.dll", "GTA5.exe", "dxgi.dll"]
        words = [word(name, 100, 10 + i * 25) for i, name in enumerate(names)]
        raw = read_rows(words)
        cropped = keep_name_column(raw, [], 270)
        self.assertIn("reshade.log7", marked(cropped))
        for i in range(8, len(names)):
            y = 10 + i * 25
            words.extend([word("11.12.2026", 280, y), word("3 KB", 550, y)])
        table = explorer_table([(words, 1, 1)], 650, raw)
        self.assertIsNotNone(table)
        rows = repair_names(read_rows(words, table=table))
        self.assertEqual(marked(rows), {"dxgi.dll", "reshade.log"}
                         | {f"reshade.log{i}" for i in range(1, 8)})

    def test_another_extension_between_logs_is_not_renamed(self):
        rows = read_rows([word(name, 100, 32 + i * 23) for i, name in enumerate(
            ("ReShade.log3", "ReShade.ini", "ReShade.log1"))])
        self.assertEqual(repair_names(rows)[1].key, "reshade.ini")

    def test_hidden_update_keeps_size_and_type_in_either_scan_order(self):
        table = ExplorerTable(100, 260, 380, 480, 585, 15, 10)
        name = word("update", 100, 32)
        with_type = read_rows([name, word("Файл RPF", 390, 32)], table=table)
        with_size = read_rows([name, word("1\u202f700\u00a0090 КБ", 500, 32)], table=table)
        for a, b in ((with_type, with_size), (with_size, with_type)):
            row, = merge_rows(a, b)
            self.assertEqual((row.key, row.size_kb), ("update.rpf", 1700090))
            self.assertEqual(marked([row]), {"update.rpf"})

    def test_rockstar_files_in_root_without_other_store_markers(self):
        table = ExplorerTable(100, 440, 580, 690, 790, 15, 10)
        words = [word(name, 100, 32 + index * 21) for index, name in enumerate(
            ("GTA5.exe", "PlayGTAV.exe", "index.bin", "uninstall.exe", "mods")
        )]
        self.assertEqual(marked(read_rows(words, table=table)), {"mods"})
        words.append(word("steam_api64.dll", 100, 137))
        self.assertIn("uninstall.exe", marked(read_rows(words, table=table)))

    def test_api_set_dlls_and_launcher_helpers_with_ocr_variants(self):
        table = ExplorerTable(100, 440, 580, 690, 790, 15, 10)
        names = [
            "8attIEye", "mods", "bink2w64.dll", "api-rns-win-core-console-II-I-O.dII",
            "api-ms-win-core-processenvironment-ll...", "RockstarSteamHeIper.exe",
            "RockstarXboxHeIper.dII", "PlayGTAV.exe",
        ]
        words = [word(name, 100, 32 + index * 21) for index, name in enumerate(names)]
        rows = read_rows(words, table=table)
        clean_helpers = read_rows([
            word("RockstarSteamHelper.exe", 100, 32 + 5 * 21),
            word("RockstarXboxHelper.dll", 100, 32 + 6 * 21),
        ], table=table)
        self.assertEqual(marked(merge_rows(rows, clean_helpers)), {
            "mods", "api-ms-win-core-console-ii-i-o.dll", "api-ms-win-core-processenvironment-ll",
            "rockstarsteamhelper.exe", "rockstarxboxhelper.dll",
        })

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
