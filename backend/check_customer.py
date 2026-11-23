"""Check Aimtec login; optionally export and read back one real queued reading."""
import argparse
import json
import time
from datetime import datetime, timezone
from urllib.parse import quote, urljoin

from .config import Config, load_env
from .integrations import Exporter
from .store import Store


def main():
    parser = argparse.ArgumentParser(description="Ověření zákaznického Aimtec API bez výpisu hesla nebo JWT")
    parser.add_argument("--send-one", action="store_true", help="Odešle nejvýše jedno skutečné měření z fronty a ověří jeho uložení")
    args = parser.parse_args()
    load_env()
    config = Config.from_env()
    if config.demo or config.api_format != "aimtec" or not config.api_auth_url:
        parser.error("Je nutné nastavit Aimtec přihlášení v .env; demo není povoleno.")
    if args.send_one and not config.api_url:
        parser.error("Export je vypnutý (API_URL je prázdné). Zapněte jej až po schválení přenosu skutečných měření.")
    store = Store(config)
    exporter = Exporter(store)
    exporter.authenticate()
    health = exporter.request(urljoin(config.api_sensors_url, "health"), expect_json=True)
    print(json.dumps({"team": config.api_username, "authenticated": bool(exporter.token),
                      "api_status": health.get("status"), "api_version": health.get("version")}, ensure_ascii=False))
    if not args.send_one:
        print("Přihlášení ověřeno. Žádná měření nebyla odeslána.")
        return
    with store.connect() as db:
        row = db.execute("""SELECT m.* FROM outbox o JOIN measurements m ON m.id=o.measurement_id
            WHERE o.next_attempt<=? ORDER BY o.next_attempt,m.id LIMIT 1""", (time.time(),)).fetchone()
    if row is None:
        print("Ve frontě není žádné měření připravené k odeslání.")
        return
    before = store.dashboard()["counters"]["exported"]
    exporter.run_once(limit=1)
    if store.dashboard()["counters"]["exported"] != before + 1:
        parser.exit(1, "Export nebyl úspěšný. Měření zůstalo ve frontě; podrobnosti jsou v provozních událostech.\n")
    uuid = exporter.aimtec.sensor_uuid(row["sensor_id"], "temperature")
    stamp = datetime.fromtimestamp(row["measured_at"], timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    saved = exporter.request(config.api_url + "/" + uuid + "/at?timestamp=" + quote(stamp, safe=""), expect_json=True)
    saved_time = datetime.fromisoformat(saved["timestamp"].replace("Z", "+00:00")).timestamp()
    if saved.get("value") != row["temperature"] or abs(saved_time - row["measured_at"]) > 0.000001:
        parser.exit(1, "API přijalo měření, ale kontrolní čtení se neshoduje. Zkontrolujte formát času a UUID.\n")
    print(json.dumps({"export_verified": True, "source": row["sensor_id"], "sensor_uuid": uuid,
                      "temperature": saved["value"], "timestamp": saved["timestamp"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
