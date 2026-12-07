"""Capture the application's real localized renderer and keyboard output.

This browser preview is not a Telegram screenshot or a live bot demonstration.
All track names and users are synthetic; no credentials, client, or API calls.
"""
from __future__ import annotations

import argparse
import asyncio
import html
from pathlib import Path
import re
import shutil


def safe_message(value: str) -> str:
    # Render the application's actual content as text, never arbitrary HTML.
    return html.escape(html.unescape(re.sub(r"<[^>]+>", "", value)))


def page(title, message, keyboard, lang):
    cells = []
    for row in keyboard.inline_keyboard:
        cells.append("<div class='row'>" + "".join(
            "<div class='button'>" + html.escape(button.text) + "</div>" for button in row
        ) + "</div>")
    direction = "rtl" if lang == "fa" else "ltr"
    return """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<style>
*{box-sizing:border-box}body{margin:0;background:#101b28;color:#e5edf5;font-family:Arial,'Noto Sans',sans-serif}
main{width:540px;max-width:100%;margin:0 auto;padding:32px 22px 24px}
header{margin-bottom:20px}.tag{font-size:11px;letter-spacing:1.4px;color:#8abbd2;font-weight:700}
h1{font-size:24px;margin:9px 0 6px;line-height:1.2}
p.note{font-size:13px;line-height:1.5;margin:0;color:#a6b8c9}
.message{background:#1d3043;border:1px solid #35536b;border-radius:16px;padding:20px;font-size:16px;line-height:1.65;white-space:pre-wrap;margin:0 0 10px;overflow-wrap:anywhere}
.row{display:flex;gap:6px;margin-top:6px}
.button{flex:1;min-width:0;background:#263f53;border:1px solid #37576c;border-radius:8px;padding:12px 8px;display:flex;align-items:center;justify-content:center;text-align:center;min-height:44px;font-size:13px;line-height:1.35;overflow-wrap:anywhere}
footer{margin-top:22px;border-top:1px solid #35536b;padding-top:12px;font-size:11px;color:#9bb0c2;line-height:1.5}
</style></head><body><main>
<header><div class="tag">TELEGRAM VOICE STREAMER / OFFLINE UI PREVIEW</div><h1>""" + html.escape(title) + """</h1>
<p class="note">Actual application text and inline keyboard output. Synthetic fixture; not a live Telegram client.</p></header>
<div dir='""" + direction + """'><div class="message">""" + safe_message(message) + "</div>" + "".join(cells) + """</div>
<footer>Rendered from the repository's localization and keyboard factories. Buttons are visual only; no Telegram actions are sent.</footer>
</main></body></html>"""


async def generate(output: Path, html_only: bool):
    from app.services.now_playing_renderer import NowPlayingContext, NowPlayingDisplayFlags, render_now_playing_text
    from app.utils.i18n import t
    from app.utils.ui import KeyboardFactory

    output.mkdir(parents=True, exist_ok=True)
    for lang in ("en", "fa"):
        content = await render_now_playing_text(
            -990000001,
            NowPlayingContext(title="Synthetic test tone", media_type="audio",
                              duration=125, requester_name="Demo requester"),
            lang=lang, flags=NowPlayingDisplayFlags(),
        )
        entries = [
            ("player", "Playback controls", content, KeyboardFactory.now_playing_controls(lang, False)),
            ("developer", "Developer administration", t(lang, "panels.developer.title"), KeyboardFactory.developer_panel(lang)),
            ("group", "Group administration", t(lang, "panels.group.title"), KeyboardFactory.group_panel(lang)),
        ]
        for slug, title, message, keyboard in entries:
            assert keyboard.inline_keyboard
            assert "[missing:" not in message
            out = output / f"{slug}-{lang}.html"
            out.write_text(page(title, message, keyboard, lang), encoding="utf-8")
    if html_only:
        return
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        browser = await pw.chromium.launch(executable_path=chrome, headless=True)
        try:
            view = await browser.new_page(viewport={"width": 540, "height": 900}, device_scale_factor=1.5)
            await view.route("**/*", lambda route: route.abort() if route.request.url.startswith(("http://", "https://")) else route.continue_())
            for document in sorted(output.glob("*.html")):
                await view.goto(document.resolve().as_uri())
                await view.locator("main").screenshot(path=document.with_suffix(".png"))
        finally:
            await browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--html-only", action="store_true")
    args = parser.parse_args()
    asyncio.run(generate(args.output, args.html_only))


if __name__ == "__main__":
    main()
