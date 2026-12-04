"""Screenshot pages of the built site.

Usage: python scripts/shoot.py [--full] [--q2] PAGE [PAGE ...]

PAGE is a path relative to docs/_site (e.g. reference/DataFrame.html). Screenshots
are written to notes/shots/ with the same base name. With `--q2`, pages come from
the q2 build (docs/_q2/_site) and the names get a `q2_` prefix.
"""

import http.server
import sys
import threading
from functools import partial
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
Q2 = "--q2" in sys.argv
SITE = ROOT / "docs" / ("_q2/_site" if Q2 else "_site")
OUT = ROOT / "notes" / "shots"


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass


def main(pages: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    handler = partial(QuietHandler, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        for rel in pages:
            page.goto(f"http://127.0.0.1:{port}/{rel}", wait_until="networkidle")
            name = ("q2_" if Q2 else "") + rel.replace("/", "_").removesuffix(".html") + ".png"
            page.screenshot(path=str(OUT / name), full_page="--full" in sys.argv)
            print(OUT / name)
        browser.close()
    server.shutdown()


if __name__ == "__main__":
    main([a for a in sys.argv[1:] if not a.startswith("--")])
