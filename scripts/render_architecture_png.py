"""Render docs/assets/architecture.svg to light/dark PNGs for README.md."""

from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SVG_FILE = ROOT / "docs" / "assets" / "architecture.svg"
EXTRA_CSS = ROOT / "docs" / "stylesheets" / "extra.css"
OUT_DIR = ROOT / "site" / "assets"


def render_theme(page, svg_markup: str, css_text: str, scheme: str, out_path: Path) -> None:
    bg = "#ffffff" if scheme == "default" else "#1e2129"
    html = f"""<!doctype html>
<html data-md-color-scheme="{scheme}">
<head>
<meta charset="utf-8" />
<style>
  :root {{
    --md-default-fg-color: {"#1e293b" if scheme == "default" else "#e2e8f0"};
    --md-default-fg-color--light: {"#64748b" if scheme == "default" else "#94a3b8"};
    --md-default-bg-color: {bg};
    --md-accent-fg-color: #0d9488;
  }}
  body {{
    margin: 0;
    padding: 16px;
    background: {bg};
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }}
  {css_text}
</style>
</head>
<body>
  <div class="arch-widget" style="border:none;background:transparent;padding:0;">
    <div class="arch-canvas-wrap" style="overflow:visible;">
      {svg_markup}
    </div>
  </div>
</body>
</html>"""
    page.set_viewport_size({"width": 1600, "height": 420})
    page.set_content(html, wait_until="load")
    svg_el = page.locator("svg.arch-svg")
    svg_el.screenshot(path=str(out_path))


def main() -> None:
    svg_markup = SVG_FILE.read_text(encoding="utf-8")
    css_text = EXTRA_CSS.read_text(encoding="utf-8")
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(device_scale_factor=2)
        render_theme(page, svg_markup, css_text, "default", OUT_DIR / "architecture-light.png")
        render_theme(page, svg_markup, css_text, "slate", OUT_DIR / "architecture-dark.png")
        browser.close()


if __name__ == "__main__":
    main()
