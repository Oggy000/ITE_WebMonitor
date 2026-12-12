"""Dvě nezávislé úlohy: MQTT přijímá zprávy, exportér odesílá frontu do Aimtec."""
import hashlib
import json
import logging
import threading
import time
import uuid
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from .validation import iso_time
from .aimtec import AimtecAdapter, SensorMappingError

LOG = logging.getLogger(__name__)


class Exporter:
    """Přihlášení, HTTP požadavky a opakování neodeslaných měření Blue."""
    def __init__(self, store):
        self.store = store
        self.config = store.config
        self.token = ""
        self.team_uuid = None
        self.last_request_at = 0
        self.aimtec = AimtecAdapter(store, self.request, lambda: self.team_uuid)

    def authenticate(self):
        c = self.config
        if not c.api_auth_url or not c.api_username or not c.api_password:
            return
        body = json.dumps({"username": c.api_username, "password": c.api_password}).encode()
        req = Request(c.api_auth_url, data=body, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as response:
            data = json.loads(response.read(65536))
        if not isinstance(data, dict):
            raise ValueError("Invalid login response")
        token = data.get("token")
        if not isinstance(token, str) or not token:
            raise ValueError("Missing JWT")
        self.token = token
        team = data.get("team")
        self.team_uuid = team.get("teamUUID") if isinstance(team, dict) else None

    def request(self, url, payload=None, expect_json=False):
        if not self.token:
            self.authenticate()
        body = json.dumps(payload, allow_nan=False).encode() if payload is not None else None
        # Při HTTP 401 se jednou znovu přihlásíme a zopakujeme stejný požadavek.
        for attempt in range(2):
            headers = {"Accept": "application/json"}
            if body is not None:
                headers.update({"Content-Type": "application/json", "Idempotency-Key": hashlib.sha256(body).hexdigest()})
            if self.token:
                headers["Authorization"] = "Bearer " + self.token
            try:
                delay = self.config.api_min_interval - (time.monotonic() - self.last_request_at)
                if delay > 0:
                    time.sleep(delay)
                self.last_request_at = time.monotonic()
                # urllib zvolí POST, pokud existuje tělo, jinak GET.
                req = Request(url, data=body, headers=headers)
                with urlopen(req, timeout=10) as response:
                    if not 200 <= response.status < 300:
                        raise ValueError("Unexpected HTTP status")
                    if expect_json:
                        return json.loads(response.read(2000000))
                return
            except HTTPError as exc:
                if exc.code == 401 and attempt == 0 and self.config.api_auth_url:
                    self.token = ""
                    self.authenticate()
                    continue
                raise

    def deliver(self, row):
        if row["sensor_id"] != "blue":
            raise SensorMappingError("Do zákaznického API se smí odesílat pouze vlastní senzor Blue.")
        # Každá veličina má u zákazníka vlastní UUID a vlastní meze.
        for payload in self.aimtec.payloads(row):
            self.request(self.config.api_url, payload=payload)
            if self.aimtec.outside_limits(payload):
                alert = {"sensorUUID": payload["sensorUUID"],
                         "value": payload["value"], "timestamp": payload["timestamp"]}
                self.request(self.config.api_alerts_url or urljoin(self.config.api_url, "alerts"), payload=alert)

    def run_once(self, now=None, limit=50):
        """Před každým odesláním vybere nejnovější měření, které už smí zkusit."""
        if self.config.demo or not self.config.api_url:
            return 0
        now = time.time() if now is None else now
        batch_started = time.monotonic()
        with self.store.connect() as db:
            retry_after = db.execute("SELECT value FROM metadata WHERE name='api_retry_after'").fetchone()
            if retry_after and float(retry_after["value"]) > now:
                return 0
        processed = 0
        for _ in range(limit):
            # Mezitím mohlo přijít nové MQTT měření. Síťové volání probíhá mimo transakci.
            with self.store.connect() as db:
                row = db.execute("""
                    SELECT m.*, o.attempts FROM outbox o
                    JOIN measurements m ON m.id=o.measurement_id
                    WHERE o.next_attempt<=? AND m.sensor_id='blue'
                    ORDER BY m.measured_at DESC, m.id DESC LIMIT 1
                """, (now + (time.monotonic() - batch_started),)).fetchone()
            if row is None:
                break
            processed += 1
            try:
                self.deliver(row)
            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError) as exc:
                # Do událostí nevkládáme hesla, tokeny ani tělo HTTP odpovědi.
                if isinstance(exc, SensorMappingError):
                    message = str(exc)
                elif isinstance(exc, HTTPError):
                    message = f"Export selhal (HTTP {exc.code})."
                else:
                    message = "Export selhal: spojení, autentizace nebo formát odpovědi."
                # Opakování po 2, 4, 8, ... sekundách, nejvýše po 300 s.
                delay = min(300, 2 ** min(row["attempts"] + 1, 9))
                rate_limited = isinstance(exc, HTTPError) and exc.code == 429
                if rate_limited:
                    try:
                        retry = exc.headers.get("Retry-After", "30")
                        try:
                            wait = int(retry)
                        except ValueError:
                            wait = parsedate_to_datetime(retry).timestamp() - time.time()
                        delay = max(delay, max(1, wait))
                    except (ValueError, TypeError, OverflowError):
                        delay = max(delay, 30)
                retry_at = now + (time.monotonic() - batch_started) + delay
                with self.store.connect() as db:
                    if rate_limited:
                        db.execute("INSERT INTO metadata VALUES ('api_retry_after',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (str(retry_at),))
                    db.execute("UPDATE outbox SET attempts=attempts+1,next_attempt=?,last_error=? WHERE measurement_id=?", (retry_at, message, row["id"]))
                    self.store.increment(db, "export_errors")
                    if row["attempts"] == 0 or row["attempts"] % 10 == 0:
                        self.store.event("export", message + f" Další pokus za {delay} s.", "error", db)
                if rate_limited:
                    break
            else:
                with self.store.connect() as db:
                    db.execute("DELETE FROM outbox WHERE measurement_id=?", (row["id"],))
                    self.store.increment(db, "exported")
                    db.execute("INSERT INTO metadata VALUES ('last_export',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (iso_time(time.time()),))
        return processed


class Runtime:
    """Spouští a ukončuje MQTT a exportní vlákno vedle webového serveru."""
    def __init__(self, store):
        self.store = store
        self.config = store.config
        self.stop_event = threading.Event()
        self.threads = []
        self.mqtt = None
        self.mqtt_status = "demo" if self.config.demo else "not_configured"
        self.started_at = time.time()
        self.exporter = Exporter(store)

    def start(self):
        if self.config.demo:
            from .demo import seed, simulate
            seed(self.store)
            self.background(lambda: simulate(self.store, self.stop_event), "demo")
            return
        if self.config.api_sensor_map.get("blue", {}).get("temperature"):
            # Kompatibilita s dřívější databází; pro stejné cíle se provede jen jednou.
            from .migrate_customer import requeue_blue
            requeue_blue(self.store, apply=True)
        self.store.event("system", "Backend spuštěn. Data a exportní fronta obnoveny z databáze.")
        if self.config.mqtt_host:
            self.start_mqtt()
        if self.config.api_url:
            def export_loop():
                while not self.stop_event.is_set():
                    try:
                        self.exporter.run_once()
                    except Exception:
                        LOG.exception("Export worker recovered from an unexpected error")
                    self.stop_event.wait(1)
            self.background(export_loop, "export")

    def background(self, target, name):
        thread = threading.Thread(target=target, name=name, daemon=True)
        thread.start()
        self.threads.append(thread)

    def start_mqtt(self):
        import paho.mqtt.client as mqtt
        c = self.config
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                             client_id=c.mqtt_client_id or "ite-blue-" + uuid.uuid4().hex[:12],
                             clean_session=False, manual_ack=True)
        if c.mqtt_username:
            client.username_pw_set(c.mqtt_username, c.mqtt_password)
        if c.mqtt_tls:
            client.tls_set(ca_certs=c.mqtt_ca or None)
        client.reconnect_delay_set(min_delay=1, max_delay=60)

        def connected(client, userdata, flags, reason, properties):
            if reason.is_failure:
                self.mqtt_status = "error"
                self.store.event("mqtt", "MQTT broker odmítl připojení.", "error")
                return
            self.mqtt_status = "subscribing"
            topics = [(t.strip(), 1) for t in c.mqtt_topics.split(",") if t.strip()]
            result, _ = client.subscribe(topics)
            if result != mqtt.MQTT_ERR_SUCCESS:
                self.mqtt_status = "error"
                self.store.event("mqtt", "Nelze odeslat MQTT subscription.", "error")

        def subscribed(client, userdata, mid, reasons, properties):
            failed = any(r.is_failure for r in reasons)
            self.mqtt_status = "error" if failed else "connected"
            self.store.event("mqtt", "MQTT odběr odmítnut." if failed else "MQTT připojeno. Odebíráme témata všech týmů.", "error" if failed else "info")

        def disconnected(client, userdata, flags, reason, properties):
            self.mqtt_status = "disconnected"
            if not self.stop_event.is_set():
                self.store.event("mqtt", "MQTT odpojeno. Automaticky obnovujeme spojení.", "warning")

        def failed(client, userdata):
            if self.mqtt_status != "disconnected":
                self.store.event("mqtt", "Broker není dostupný. Připojení bude opakováno.", "warning")
            self.mqtt_status = "disconnected"

        def received(client, userdata, message):
            try:
                self.store.ingest(message.payload, topic=message.topic)
                # Potvrzení až po zápisu; potvrzujeme i odmítnuté zprávy, aby se nevracely.
                if message.qos:
                    client.ack(message.mid, message.qos)
            except Exception:
                LOG.exception("MQTT processing failed; reconnecting for redelivery")
                client.disconnect()
                self.background(self.reconnect, "mqtt-recovery")

        client.on_connect = connected
        client.on_subscribe = subscribed
        client.on_disconnect = disconnected
        client.on_connect_fail = failed
        client.on_message = received
        self.mqtt = client
        self.mqtt_status = "connecting"
        client.connect_async(c.mqtt_host, c.mqtt_port, keepalive=60)
        client.loop_start()

    def reconnect(self):
        # Ruční disconnect po chybě DB ukončí smyčku paho, proto ji obnovíme.
        self.mqtt.loop_stop()
        while not self.stop_event.wait(2):
            try:
                self.mqtt.reconnect()
                self.mqtt.loop_start()
                return
            except OSError:
                continue

    def health(self):
        c = self.config
        return {"mqtt": self.mqtt_status, "uptime_seconds": int(time.time() - self.started_at),
                "mqtt_configured": bool(c.mqtt_host) and not c.demo,
                "topics": c.mqtt_topics.split(","),
                "export_host": urlsplit(c.api_url).hostname if c.api_url else None,
                "storage": "SQLite · WAL", "timestamp_format": "utc_naive"}

    def stop(self):
        self.stop_event.set()
        if self.mqtt:
            self.mqtt.disconnect()
            self.mqtt.loop_stop()
        for thread in self.threads:
            thread.join(timeout=12)
