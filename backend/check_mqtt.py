"""Read-only broker diagnostic with an isolated database and unique MQTT client."""
import argparse
import tempfile
import time
import uuid
from pathlib import Path

from .config import Config, load_env
from .integrations import Runtime
from .store import Store


def main():
    parser = argparse.ArgumentParser(description="Ověří MQTT připojení a validaci skutečných zpráv bez publikování nebo zákaznických exportů.")
    parser.add_argument("--seconds", type=int, default=75, help="Doba odběru; výchozí 75 s při 60s periodě senzoru")
    args = parser.parse_args()
    if not 1 <= args.seconds <= 600:
        parser.error("--seconds musí být 1–600")
    load_env()
    config = Config.from_env()
    if config.demo:
        parser.error("Nastavte DEMO_MODE=false; tento příkaz kontroluje skutečný broker.")
    if not config.mqtt_host:
        parser.error("Nastavte MQTT_HOST a přihlašovací údaje v .env.")
    config.mqtt_client_id = "ite26-blue-check-" + uuid.uuid4().hex[:12]
    config.api_url = ""
    with tempfile.TemporaryDirectory(prefix="ite-mqtt-check-") as directory:
        config.database = str(Path(directory) / "check.sqlite3")
        store = Store(config)
        runtime = Runtime(store)
        print(f"Broker {config.mqtt_host}:{config.mqtt_port}; odběr {config.mqtt_topics}", flush=True)
        print(f"Pouze odběr po dobu {args.seconds} s; žádná publikace ani zákaznický export.", flush=True)
        previous = None
        try:
            runtime.start()
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline:
                dash = store.dashboard()
                current = runtime.mqtt_status, dash["counters"]["valid"], dash["counters"]["invalid"]
                if current != previous:
                    print(f"MQTT: {current[0]} | platná měření: {current[1]} | odmítnuté zprávy: {current[2]}", flush=True)
                    previous = current
                runtime.stop_event.wait(min(1, max(0, deadline - time.monotonic())))
            dash = store.dashboard()
            for sensor in dash["sensors"]:
                print(f"{sensor['id']}: {sensor['total_count']} měření, teplota {sensor['temperature']}, poslední čas UTC {sensor['last_measured_at']}", flush=True)
            for event in reversed(dash["events"]):
                if event["level"] != "info":
                    print(f"{event['category']}: {event['message']}", flush=True)
            if not any(s["total_count"] for s in dash["sensors"] if s["team"] == "blue"):
                print("V tomto intervalu nepřišlo platné měření Blue. Zkontrolujte zařízení, ite26/blue a případné chyby validace výše.", flush=True)
            return 0 if runtime.mqtt_status == "connected" else 1
        finally:
            runtime.stop()


if __name__ == "__main__":
    raise SystemExit(main())
