"""Real Chrome + real local WSGI/SQLite fixture; no external MQTT/API writes.

Run: .venv/bin/python tests/browser_smoke.py
Uses the system Chrome, or CHROME_PATH. Install requirements-dev.txt first.
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.sync_api import expect, sync_playwright
from waitress import create_server

from backend.app import create_app
from backend.config import Config
from backend.demo import message
from backend.integrations import Runtime
from backend.store import Store


def main():
    with tempfile.TemporaryDirectory() as tmp:
        config = Config(database=str(Path(tmp) / "browser.sqlite3"), refresh_seconds=1)
        store = Store(config)
        now = time.time()
        for index in range(60):
            ago = index * 60 + 1
            for sensor, temp in (("blue", 23.5), ("green", 22.5)):
                store.ingest(message(config, sensor, temp + index / 100, now - ago), now=now)
            store.ingest(message(config, "red", 35.5 + index / 100, now - ago - 600), now=now)
        runtime = Runtime(store)
        server = create_server(create_app(store, runtime), host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.effective_port}"
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.getenv("CHROME_PATH", "/usr/bin/google-chrome"), headless=True, args=["--no-sandbox"])
                context = browser.new_context(viewport={"width":1440,"height":1100}, accept_downloads=True)
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(url)
                blue = page.locator('#sensors [data-team="blue"]')
                red = page.locator('#sensors [data-team="red"]')
                white = page.locator('#sensors [data-team="white"]')
                page.wait_for_selector('#charts .card')
                assert page.locator('#sensors .card').count() == 4
                assert 'Aktuální' in blue.locator('.status').inner_text()
                assert 'blue' in blue.locator('.id').inner_text()
                assert blue.locator('time').get_attribute('datetime')
                assert blue.locator('.average').inner_text() != '—'
                assert blue.locator('.count').inner_text() == '60'
                assert blue.locator('.total').inner_text() == '60'
                assert 'Neaktuální' in red.locator('.status').inner_text()
                assert 'mimo rozsah' in red.locator('.range').inner_text()
                assert 'Čeká na data' in white.locator('.status').inner_text()
                assert white.locator('.average').inner_text() == '—'
                assert page.locator('#charts figure:visible').count() == 3
                assert page.locator('#charts [data-team="blue"] .line').get_attribute('d')
                assert page.locator('#charts [data-team="white"] .empty').is_visible()
                assert page.locator('#charts').bounding_box()['y'] > page.locator('#sensors').bounding_box()['y']
                Path("test-results").mkdir(exist_ok=True)
                page.screenshot(path="test-results/desktop.png", full_page=True)
                for width in (360, 390, 768, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.set_viewport_size({"width": 390, "height": 844})
                page.screenshot(path="test-results/mobile.png", full_page=True)

                store.ingest(message(config, "white", 21, time.time() - 131), topic="ite26/white")
                expect(white.locator(".status")).to_have_text("Neaktuální")
                store.ingest(message(config, "white", 22, time.time()), topic="ite26/white")
                expect(white.locator(".status")).to_have_text("Aktuální")
                store.ingest(message(config, "blue", 27.77, time.time()))
                expect(blue.locator(".temperature")).to_have_text("27,77")
                assert 'mimo rozsah' in blue.locator('.range').inner_text()
                page.route("**/api/history?**", lambda route: route.abort())
                page.wait_for_selector("#history-error", state="visible")
                assert blue.is_visible()
                page.unroute("**/api/history?**")
                page.wait_for_selector("#history-error", state="hidden")
                page.route("**/api/dashboard", lambda route: route.abort())
                page.wait_for_selector("#error", state="visible")
                page.unroute("**/api/dashboard")
                page.wait_for_selector("#error", state="hidden")
                assert not errors, errors
                browser.close()
                print("OK: přehled, grafy, mobil, automatická obnova a zotavení po výpadku.")
        finally:
            server.close()


if __name__ == "__main__":
    main()
