"""Stdlib-only tests for the built-index CSP check (PPS-307)."""

from pathlib import Path
import tempfile
import unittest

import check_built_index as check

GOOD = """<!doctype html><html><head>
<link rel="stylesheet" href="styles-ABC.css">
<script src="main-ABC.js" type="module"></script>
</head><body><app-root></app-root></body></html>"""

# What Angular's critical-CSS inlining emitted on hosted (2026-12-08).
BEASTIES = """<!doctype html><html><head>
<style>body{margin:0}</style>
<link rel="stylesheet" href="styles-ABC.css" media="print" data-beasties-media="all">
<script>document.querySelectorAll('link[data-beasties-media]').forEach(function(l){l.media=l.getAttribute('data-beasties-media')})</script>
<noscript><link rel="stylesheet" href="styles-ABC.css"></noscript>
<script src="main-ABC.js" type="module"></script>
</head><body></body></html>"""


class CheckBuiltIndexTests(unittest.TestCase):
    def test_a_plain_build_passes(self) -> None:
        self.assertEqual(check.problems(GOOD), [])

    def test_the_csp_blocked_critical_css_loader_fails(self) -> None:
        found = check.problems(BEASTIES)
        self.assertTrue(any("inline <script>" in p for p in found), found)
        self.assertTrue(any('media="print"' in p for p in found), found)

    def test_a_stylesheet_inside_noscript_is_not_flagged(self) -> None:
        html = GOOD.replace(
            "</head>", '<noscript><link rel="stylesheet" href="a.css" media="print"></noscript></head>'
        )
        self.assertEqual(check.problems(html), [])

    def test_a_missing_global_stylesheet_fails(self) -> None:
        """Review F2: no styles-*.css link at all must not pass either."""
        found = check.problems(GOOD.replace('<link rel="stylesheet" href="styles-ABC.css">', ""))
        self.assertTrue(any("no screen stylesheet" in p for p in found), found)

    def test_the_global_stylesheet_only_inside_noscript_fails(self) -> None:
        html = GOOD.replace(
            '<link rel="stylesheet" href="styles-ABC.css">',
            '<noscript><link rel="stylesheet" href="styles-ABC.css"></noscript>',
        )
        self.assertTrue(any("no screen stylesheet" in p for p in check.problems(html)))

    def test_a_json_data_script_is_allowed(self) -> None:
        html = GOOD.replace("</head>", '<script type="application/json" id="x">{}</script></head>')
        self.assertEqual(check.problems(html), [])

    def test_the_cli_exits_non_zero_on_a_problem(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            bad = Path(directory) / "index.html"
            bad.write_text(BEASTIES, encoding="utf-8")
            self.assertEqual(check.main([str(bad)]), 1)
            bad.write_text(GOOD, encoding="utf-8")
            self.assertEqual(check.main([str(bad)]), 0)


if __name__ == "__main__":
    unittest.main()
