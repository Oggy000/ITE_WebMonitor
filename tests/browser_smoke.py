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

from playwright.sync_api import sync_playwright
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
                requests = []
                page.on("request", lambda req: requests.append(req.url))
                page.goto(url)
                page.wait_for_selector(".sensor-card")
                assert page.locator(".sensor-card").count() == 4
                assert page.locator(".sensor-status.offline").count() == 1
                assert page.locator(".sensor-status.waiting").count() == 1
                assert page.locator(".sensor-temperature.warning").count() == 1
                assert page.locator(".alert-row").count() == 3
                assert page.locator(".sensor-stats").count() == 4
                assert page.locator(".sensor-stats > div").count() == 12
                assert "Platná měření celkem" in page.locator(".sensor-stats").first.inner_text()
                assert page.locator(".sensor-limit").count() == 4
                assert page.locator(".sensor-last strong").first.inner_text() != "Zatím žádné"
                assert not page.locator("#history-view").is_visible()
                assert not page.locator("#mode-notice").is_visible()
                assert not any("/api/history" in request for request in requests), "Overview should not load history"
                Path("test-results").mkdir(exist_ok=True)
                page.screenshot(path="test-results/desktop.png", full_page=True)

                # Each card opens this sensor's real chart and table directly.
                page.locator('[data-sensor="blue"] .sensor-history').click()
                page.wait_for_function("() => document.querySelectorAll('.chart-line').length === 1")
                assert page.locator("#history-sensor").input_value() == "blue"
                assert not page.locator("#sensor-grid").is_visible()
                page.wait_for_function("() => document.querySelectorAll('#measurement-rows .table-sensor').length === 10 && [...document.querySelectorAll('#measurement-rows .table-sensor')].every(el => el.textContent === 'Senzor Blue')")
                page.locator('[data-hours="1"]').click()
                page.wait_for_function("() => document.querySelector('#table-description').textContent.includes('poslední hodinu')")
                first_row = page.locator("#measurement-rows tr").first.inner_text()
                page.locator("#next-page").click()
                page.wait_for_function("() => document.querySelector('#table-pagination').textContent.startsWith('11')")
                assert page.locator("#measurement-rows tr").first.inner_text() != first_row
                page.locator("#previous-page").click()
                with page.expect_download() as info:
                    page.locator(".export-link").click()
                downloaded = info.value
                downloaded.save_as(str(Path(tmp) / "measurements.csv"))
                content = (Path(tmp) / "measurements.csv").read_text()
                assert "blue," in content and "red," not in content
                page.locator("#history-sensor").select_option("")
                page.wait_for_function("() => document.querySelectorAll('.chart-line').length === 4")
                page.locator('[data-series="red"]').click()
                assert page.locator('[data-series="red"]').get_attribute("aria-pressed") == "false"
                page.screenshot(path="test-results/history.png", full_page=True)

                page.locator('[data-nav="system"]').click()
                assert page.locator(".system-card").count() == 3
                assert not page.locator("#config-details").is_visible()
                page.locator(".config-panel summary").click()
                assert page.locator("#config-details").is_visible()
                page.locator(".events-panel summary").click()
                assert page.locator("#event-list").is_visible()
                page.screenshot(path="test-results/system.png", full_page=True)
                for view in ("overview", "history", "system"):
                    page.locator(f'[data-nav="{view}"]').click()
                    for width in (360, 390, 768, 1024, 1440):
                        page.set_viewport_size({"width":width,"height":1000})
                        page.wait_for_timeout(50)
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"Horizontal overflow in {view} at {width}px"

                page.locator('[data-nav="overview"]').click()
                page.set_viewport_size({"width":390,"height":844})
                page.screenshot(path="test-results/mobile.png", full_page=True)
                # Automatic refresh picks up a real new database measurement.
                store.ingest(message(config,"blue",27.77,time.time()))
                page.wait_for_function("() => document.querySelector('.sensor-temperature').textContent.includes('27,77')")
                # Deep links work after reloading, including the sensor filter.
                page.goto(url + '/#history?sensor=red')
                page.wait_for_function("() => document.querySelectorAll('#measurement-rows .table-sensor').length > 0 && [...document.querySelectorAll('#measurement-rows .table-sensor')].every(el => el.textContent === 'Senzor Red')")
                assert page.locator("#history-sensor").input_value() == "red"
                # A failed history request is visible and can recover independently.
                page.route("**/api/history?**", lambda route: route.abort())
                page.locator('[data-hours="6"]').click()
                page.wait_for_selector("#history-error", state="visible")
                page.unroute("**/api/history?**")
                page.locator("#refresh-button").click()
                page.wait_for_selector("#history-error", state="hidden")
                # A transport failure must be visible rather than claiming fresh data.
                page.route("**/api/dashboard", lambda route: route.abort())
                page.wait_for_selector("#connection-error", state="visible", timeout=10000)
                page.unroute("**/api/dashboard")
                page.locator("#retry-button").click()
                page.wait_for_selector("#connection-error", state="hidden", timeout=10000)
                assert not errors, errors
                browser.close()
                print("Browser checks passed: focused overview, per-sensor history links, three tabs, charts/filters, CSV, mobile layouts, live refresh and failure recovery.")
        finally:
            server.close()


if __name__ == "__main__":
    main()
