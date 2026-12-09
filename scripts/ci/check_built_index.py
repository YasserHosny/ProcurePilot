"""Fail the build when the built index.html relies on what the production CSP blocks (PPS-307).

nginx serves the app with `script-src 'self'`, so an inline <script> never runs there. Angular's
critical-CSS inlining loads the global stylesheet as `media="print"` and flips it to `all` with an
inline script; under that CSP the flip never happens and the stylesheet never applies on screen.

usage: python3 scripts/ci/check_built_index.py apps/web/dist/web/browser/index.html
"""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import sys

# Script types the browser doesn't execute, so `script-src` doesn't apply to them.
_DATA_SCRIPT_TYPES = {"application/json", "application/ld+json", "importmap"}


class _IndexScanner(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.problems: list[str] = []
        self._noscript = 0
        self._inline_script = False
        self.screen_stylesheet = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        if tag == "noscript":
            self._noscript += 1
        elif tag == "script":
            data = attributes.get("type", "").lower() in _DATA_SCRIPT_TYPES
            self._inline_script = "src" not in attributes and not data
        elif tag == "link" and not self._noscript:
            is_stylesheet = "stylesheet" in attributes.get("rel", "").split()
            media = attributes.get("media", "").strip().lower()
            is_global = Path(attributes.get("href", "")).name.startswith("styles-")
            if is_stylesheet and is_global and media in ("", "all", "screen"):
                self.screen_stylesheet = True
            if is_stylesheet and media == "print":
                self.problems.append(
                    f'stylesheet {attributes.get("href", "?")} has media="print": it never applies '
                    "on screen unless an inline script switches it, which the CSP blocks"
                )
        for name in attributes:
            if name.startswith("on") and tag != "noscript":
                self.problems.append(f"inline event handler {name}= on <{tag}>: the CSP blocks it")

    def handle_endtag(self, tag: str) -> None:
        if tag == "noscript" and self._noscript:
            self._noscript -= 1
        elif tag == "script":
            self._inline_script = False

    def handle_data(self, data: str) -> None:
        if self._inline_script and data.strip():
            self.problems.append(
                f"inline <script> ({data.strip()[:60]}…): the CSP's script-src 'self' blocks it"
            )
            self._inline_script = False


def problems(html: str) -> list[str]:
    scanner = _IndexScanner()
    scanner.feed(html)
    scanner.close()
    if not scanner.screen_stylesheet:
        scanner.problems.append(
            "no screen stylesheet: the global styles-*.css must load outside <noscript>, "
            'without media="print"'
        )
    return scanner.problems


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    found = problems(Path(argv[0]).read_text(encoding="utf-8"))
    for problem in found:
        print(f"::error::{argv[0]}: {problem}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
