"""Check Aimtec login; optionally verify one temperature without draining the queue."""
import argparse
import json
from datetime import datetime, timezone
from urllib.parse import quote, urljoin

from .config import Config, load_env
from .integrations import Exporter
from .store import Store


def main():
    parser = argparse.ArgumentParser(description="Ověření zákaznického Aimtec API bez výpisu hesla nebo JWT")
    parser.add_argument("--send-one", action="store_true", help="Ověří jednu skutečnou teplotu; ostatní veličiny ani frontu neodesílá")
    args = parser.parse_args()
    load_env()
    config = Config.from_env()
    if config.demo or config.api_format != "aimtec" or not all((config.api_auth_url, config.api_username, config.api_password)):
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
            WHERE m.sensor_id='blue' ORDER BY o.next_attempt,m.id LIMIT 1""").fetchone()
    if row is None:
        print("Ve frontě není žádné měření pro ověření.")
        return
    uuid = exporter.aimtec.sensor_uuid(row["sensor_id"], "temperature")
    stamp = datetime.fromtimestamp(row["measured_at"], timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    # Only the one selected temperature is authorized by this verification mode.
    exporter.request(config.api_url, payload={"sensorUUID": uuid, "value": row["temperature"],
                                            "timestamp": stamp, "status": "OK"})
    # The live API does not decode escaped colons in query parameters. Colons
    # are valid URI query characters, and our timestamps always use UTC Z.
    saved = exporter.request(config.api_url + "/" + uuid + "/at?timestamp=" + quote(stamp, safe=":"), expect_json=True)
    saved_time = datetime.fromisoformat(saved["timestamp"].replace("Z", "+00:00")).timestamp()
    if saved.get("sensorUUID") != uuid or saved.get("value") != row["temperature"] or abs(saved_time - row["measured_at"]) > 0.000001:
        parser.exit(1, "API přijalo měření, ale kontrolní čtení se neshoduje. Zkontrolujte formát času a UUID.\n")
    result = {"export_verified": True, "source": row["sensor_id"], "quantity": "temperature", "sensor_uuid": uuid,
              "temperature": saved["value"], "timestamp": saved["timestamp"], "queue_unchanged": True}
    with store.connect() as db:
        db.execute("INSERT INTO metadata(name,value) VALUES ('last_customer_verification',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (json.dumps(result),))
        store.event("export", f"Ověřeno odeslání a zpětné načtení jedné teploty ({row['sensor_id']}). Ostatní veličiny a původní fronta zůstaly beze změny.", db=db)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
