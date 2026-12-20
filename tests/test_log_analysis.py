import unittest

from majestic_log_analyzer.analysis import analyze
from majestic_log_analyzer.log_metadata import extract_metadata
from majestic_log_analyzer.models import Rule
from majestic_log_analyzer.normalization import extract_context


class AnalysisTests(unittest.TestCase):
    def test_any_of_uses_the_matching_alternative_in_last_session(self):
        rule = Rule("rockstar", "Rockstar", log_type="main",
                    any_of=["1.500.7", "1.000.7", "1.000.0"])
        for code in rule.any_of:
            text = f"1.500.7\n(startup)\nОшибка {code}\n"
            finding, = analyze([("main.log", text)], [rule], [])
            self.assertEqual(finding.file_pos, text.rindex(code))
            self.assertEqual(finding.file_match_len, len(code))
        self.assertFalse(analyze([("main.log", "1.500.7\n(startup)\n")], [rule], []))

    def test_bridge_filename_keeps_metadata_and_rule_filter(self):
        name = "bridge_" + "0123456789abcdef" * 2 + "_client.log"
        text = "Connect id: ro12\nfailed"
        self.assertEqual(extract_metadata(name, text)["project"], "ro")
        rule = Rule("failed", "Failed", log_type="client", all_of=["failed"])
        finding, = analyze([(name, text)], [rule], [])
        self.assertEqual(finding.log_type, "client")

    def test_context_for_match_at_line_start(self):
        text = "0\n1\n2\n3\n4\n5\n6\n"
        self.assertEqual(extract_context(text, text.index("3"), 1), "1\n2\n3\n4\n5\n")
        self.assertEqual(extract_context(text, 0, 1), "0\n1\n2\n")
        self.assertEqual(extract_context(text, text.index("6"), 1), "4\n5\n6\n")

    def test_count_check_does_not_highlight_unrelated_text(self):
        rule = Rule("count", "Count", custom_check="duplicate_count",
                    count_pattern="needle", count_expected=[2])
        present, missing = analyze([("a.log", "needle at start"), ("b.log", "other")], [rule], [])
        self.assertIn("needle at start", present.context)
        self.assertEqual(missing.file_match_len, 0)
