"""Plays the game in a real browser (Playwright + Chrome) against a fake Ollama and fake Cloudflare,
and saves screenshots. Not part of the unit tests: it needs `pip install playwright`.

    python3 tests/browser_check.py [screenshot folder]
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parent
sys.path.insert(0, str(HERE))
from fake_cloudflare import ACCOUNT, GOOD_TOKEN, Fake  # noqa: E402
from fake_ollama import FakeOllama  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())
OUT.mkdir(parents=True, exist_ok=True)


def main() -> int:
    cloud = Fake()
    cloud.delay = 0.6  # like a real picture: the badge shows for a moment
    cloud.start()
    ollama = FakeOllama(chunk=10, delay=0.03).start()
    work = Path(tempfile.mkdtemp())
    config = work / "config"
    config.mkdir()
    (config / "settings.json").write_text(json.dumps({"account_id": ACCOUNT, "api_token": GOOD_TOKEN}))
    env = dict(os.environ, STORY_PICTURES_API=cloud.url, STORY_PICTURES_CONFIG=str(config))
    port = 8791
    server = subprocess.Popen([sys.executable, str(GAME / "dm.py"), "--web", "--no-browser", "--port", str(port),
                               "--host", ollama.url, "--saves", str(work / "saves")], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}/"
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "api/hello", timeout=1)
            break
        except OSError:
            time.sleep(0.2)
    problems = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            page.on("console", lambda m: problems.append(f"console {m.type}: {m.text}") if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: problems.append(f"page error: {e}"))
            page.goto(base)
            page.wait_for_selector("#newbtn")
            page.screenshot(path=str(OUT / "1-title.png"))
            page.click("#newbtn")
            page.wait_for_selector("#cstyle .pick")
            assert page.is_visible("#cpics"), "the looks and style fields should show"
            page.fill("#cname", "Wren")
            page.fill("#clooks", "young woman, short copper hair, freckles, green hooded cloak")
            page.click("#cstyle .pick[data-s='storybook']")
            page.screenshot(path=str(OUT / "2-create.png"), full_page=True)
            page.click("#cbegin")
            page.wait_for_selector("#painting.on", timeout=8000)
            page.screenshot(path=str(OUT / "3-painting.png"))
            page.wait_for_selector("#picture img.on", timeout=15000)
            page.wait_for_function("!document.querySelector('#painting').classList.contains('on')", timeout=8000)
            time.sleep(1.6)
            page.screenshot(path=str(OUT / "4-picture.png"))
            first = page.get_attribute("#picture img.on", "src")

            page.fill("#input", "I talk to the innkeeper")
            page.keyboard.press("Enter")
            page.wait_for_function(f"(() => {{ const i = document.querySelector('#picture img.on'); return i && !i.src.endsWith('{first}'); }})()", timeout=15000)
            time.sleep(1.6)
            page.screenshot(path=str(OUT / "5-second-picture.png"))

            page.click("#picbtn")
            page.wait_for_selector("#plooks button img")
            page.screenshot(path=str(OUT / "6-panel.png"))
            names = page.eval_on_selector_all("#plooks span", "els => els.map(e => e.textContent)")
            assert {"Wren", "Hobb", "The Gilded Goose"} <= set(names), names
            page.click("#pall")
            page.wait_for_selector("#viewer:not([hidden]) #vimg")
            time.sleep(0.5)
            page.screenshot(path=str(OUT / "7-viewer.png"))
            page.keyboard.press("ArrowLeft")
            assert "1 of 2" in page.inner_text("#vtext").lower(), page.inner_text("#vtext")
            page.keyboard.press("Escape")
            assert page.is_hidden("#viewer")

            # Undo goes back to the first picture.
            page.click("#undo")
            page.wait_for_function(f"(() => {{ const i = document.querySelector('#picture img.on'); return i && i.src.endsWith('{first}'); }})()", timeout=8000)

            # Pictures off: back to the silhouette.
            page.click("#picbtn")
            page.click("#ptoggle")
            page.wait_for_function("!document.querySelector('#picture').classList.contains('has')")
            page.screenshot(path=str(OUT / "8-off.png"))
            page.click("#ptoggle")
            page.wait_for_selector("#picture img.on")

            # Leave: the title screen shows the adventure's latest picture.
            page.keyboard.press("Escape")
            page.click("#leave")
            page.wait_for_selector(".save .thumb")
            time.sleep(0.6)
            page.screenshot(path=str(OUT / "9-title-again.png"))

            # Delete the adventure, undo, then delete it again and remove it for good.
            page.click(".saveitem .del")
            page.wait_for_selector(".saveitem .foot .yes")
            assert "Delete Wren" in page.inner_text(".saveitem .foot"), page.inner_text(".saveitem .foot")
            page.screenshot(path=str(OUT / "10-delete-ask.png"))
            page.click(".saveitem .foot .no")
            page.wait_for_selector(".saveitem .del")
            page.click(".saveitem .del")
            page.click(".saveitem .foot .yes")
            page.wait_for_function("!document.querySelector('.saveitem')")
            page.wait_for_selector("#toast.on button")
            page.screenshot(path=str(OUT / "11-deleted-undo.png"))
            page.click("#toast button")
            page.wait_for_selector(".saveitem .del")
            assert page.is_hidden("#trashline") if page.query_selector("#trashline") else True
            page.click(".saveitem .del")
            page.click(".saveitem .foot .yes")
            page.wait_for_selector("#emptybtn")
            page.screenshot(path=str(OUT / "12-deleted-kept.png"))
            page.click("#emptybtn")
            page.click("#trashline .yes")
            page.wait_for_function("!document.querySelector('#trashline')")
            browser.close()
    finally:
        server.terminate()
        out = server.communicate(timeout=10)[0].decode()
        cloud.stop()
        ollama.stop()
    bad = [p for p in problems if "favicon" not in p]
    print("server said:\n" + out)
    print("screenshots in", OUT)
    print("browser problems:", bad or "none")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
