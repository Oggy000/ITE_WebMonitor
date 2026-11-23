"""Background integrations. MQTT input and HTTP export never block web requests."""
import hashlib
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from .validation import iso_time
from .aimtec import AimtecAdapter, SensorMappingError

LOG = logging.getLogger(__name__)


class Exporter:
    def __init__(self, store):
        self.store = store
        self.config = store.config
        self.token = self.config.api_token
        self.team_uuid = None
        self.last_request_at = 0
        self.aimtec = AimtecAdapter(store, self.request, lambda: self.team_uuid)

    def authenticate(self):
        c = self.config
        if not c.api_auth_url or not c.api_username or not c.api_password:
            return
        body = json.dumps({c.api_auth_user_field: c.api_username,
                           c.api_auth_password_field: c.api_password}).encode()
        req = Request(c.api_auth_url, data=body, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as response:
            data = json.loads(response.read(65536))
        if not isinstance(data, dict):
            raise ValueError("Invalid login response")
        # Dot notation supports responses such as {"data":{"access_token":"..."}}.
        token = data
        for key in c.api_auth_token_field.split("."):
            token = token[key]
        if not isinstance(token, str) or not token:
            raise ValueError("Missing JWT")
        self.token = token
        team = data.get("team")
        self.team_uuid = team.get("teamUUID") if isinstance(team, dict) else None

    def payload(self, row):
        c = self.config
        stamp = row["measured_at"]
        if c.export_timestamp_format == "utc_naive":
            stamp = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")
        elif c.export_timestamp_format == "iso":
            stamp = iso_time(stamp)
        elif c.export_timestamp_format == "unix_ms":
            stamp = int(stamp * 1000)
        body = {c.export_field_sensor: row["sensor_id"], c.export_field_value: row["temperature"],
                c.export_field_timestamp: stamp}
        for key in ("humidity", "illumination"):
            if row[key] is not None:
                body[key] = row[key]
        return body

    def request(self, url, payload=None, expect_json=False, method=None):
        if not self.token:
            self.authenticate()
        body = json.dumps(payload, allow_nan=False).encode() if payload is not None else None
        # Stable across retries and restarts; recipient may use this for idempotency.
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
                req = Request(url, data=body, headers=headers, method=method or ("POST" if body is not None else "GET"))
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
        if self.config.api_format == "aimtec":
            for payload in self.aimtec.payloads(row):
                self.request(self.config.api_url, payload=payload)
            low, high = self.config.temperature_limits(row["sensor_id"])
            if row["temperature"] < low or row["temperature"] > high:
                # A valid out-of-range reading must produce both a measurement
                # and a customer alert. Keep it queued until both succeed.
                alert = {"sensorUUID": self.aimtec.sensor_uuid(row["sensor_id"], "temperature"),
                         "value": row["temperature"], "timestamp": self.aimtec.timestamp(row)}
                self.request(self.config.api_alerts_url or urljoin(self.config.api_url, "alerts"), payload=alert)
        else:
            self.request(self.config.api_url, payload=self.payload(row))

    def run_once(self, now=None, limit=50):
        if self.config.demo or not self.config.api_url:
            return 0
        now = time.time() if now is None else now
        batch_started = time.monotonic()
        with self.store.connect() as db:
            retry_after = db.execute("SELECT value FROM metadata WHERE name='api_retry_after'").fetchone()
            if retry_after and float(retry_after["value"]) > now:
                return 0
            rows = db.execute("""SELECT m.*,o.attempts FROM outbox o JOIN measurements m
                ON m.id=o.measurement_id WHERE o.next_attempt<=? AND m.sensor_id='blue'
                ORDER BY CASE WHEN m.measured_at>=? THEN 0 ELSE 1 END,
                    o.next_attempt,m.id LIMIT ?""", (now, now - 300, limit)).fetchall()
        processed = 0
        for row in rows:
            processed += 1
            try:
                self.deliver(row)
            except (HTTPError, URLError, OSError, ValueError, KeyError, TypeError) as exc:
                # Do not log response bodies, URLs or exception strings containing credentials.
                message = str(exc) if isinstance(exc, SensorMappingError) else (f"Export selhal (HTTP {exc.code})." if isinstance(exc, HTTPError) else "Export selhal: spojení, autentizace nebo formát odpovědi.")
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
        if self.config.api_format == "aimtec" and self.config.api_sensor_map.get("blue", {}).get("temperature"):
            # Also cover direct local/systemd startup, before any workers run.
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
                # Reject a valid payload if it claims a different team than its topic.
                try:
                    data = json.loads(message.payload) if len(message.payload) <= 16384 else None
                    sensor = data.get(c.field_sensor) if isinstance(data, dict) else None
                    mismatch = sensor is not None and message.topic.startswith("ite26/") and message.topic != "ite26/" + str(sensor)
                except (ValueError, UnicodeError, RecursionError):
                    mismatch = False
                if mismatch:
                    with self.store.connect() as db:
                        self.store.increment(db, "invalid")
                        self.store.event("validation", "Tým ve zprávě neodpovídá MQTT tématu.", "error", db)
                else:
                    self.store.ingest(message.payload)
                # ACK only after the database commit (also ACK rejected poison messages).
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
        # disconnect() ends paho's loop thread; restart it after manual recovery.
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
                "storage": "SQLite · WAL", "timestamp_format": c.timestamp_format}

    def stop(self):
        self.stop_event.set()
        if self.mqtt:
            self.mqtt.disconnect()
            self.mqtt.loop_stop()
        for thread in self.threads:
            thread.join(timeout=12)
