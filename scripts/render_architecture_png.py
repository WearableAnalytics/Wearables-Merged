"""Render the built Zensical architecture diagram (site/) to light/dark PNGs for README.md"""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = ROOT / "site"
OUT_DIR = SITE_DIR / "assets"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def main() -> None:
    if not SITE_DIR.exists():
        raise RuntimeError(f"Built site directory not found: {SITE_DIR}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    handler = partial(QuietHandler, directory=str(SITE_DIR))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1680, "height": 900}, device_scale_factor=2)
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_selector("svg.arch-svg")

            wrap = page.locator(".arch-canvas-wrap")
            for scheme, filename in [("default", "architecture-light.png"), ("slate", "architecture-dark.png")]:
                page.evaluate(
                    """(s) => {
                        document.documentElement.setAttribute('data-md-color-scheme', s);
                        document.body.setAttribute('data-md-color-scheme', s);
                    }""",
                    scheme,
                )
                page.wait_for_timeout(150)
                wrap.screenshot(path=str(OUT_DIR / filename))

            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
