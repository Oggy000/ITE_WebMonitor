import json
import hashlib
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from backend.app import create_app
from backend.config import Config
from backend.demo import message, seed
from backend.integrations import Exporter, Runtime
from backend.migrate_customer import requeue_blue
from backend.store import Store


class PlatformTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(database=str(Path(self.tmp.name) / "test.sqlite3"), ingest_token="test-only-token")
        self.store = Store(self.config)
        self.runtime = Runtime(self.store)
        self.client = create_app(self.store, self.runtime).test_client()
        self.now = round(time.time(), 6)

    def tearDown(self):
        self.tmp.cleanup()

    def raw(self, sensor="blue", value=23.25, ago=0):
        return message(self.config, sensor, value, self.now - ago)

    def add(self, sensor="blue", value=23.25, ago=0):
        return self.store.ingest(self.raw(sensor, value, ago), now=self.now)

    def test_all_teams_and_optional_fields(self):
        for sensor in ("blue", "green", "red", "white"):
            self.assertEqual(self.add(sensor)["status"], "accepted")
        data = json.loads(self.raw(ago=1))
        data.update(humidity=65.5, illumination=1043)
        self.assertEqual(self.store.ingest(json.dumps(data), now=self.now)["status"], "accepted")
        dash = self.store.dashboard(self.now)
        self.assertEqual(len(dash["sensors"]), 4)
        self.assertEqual(dash["counters"]["valid"], 5)

    def test_malformed_input_does_not_change_valid_measurements(self):
        good = json.loads(self.raw())
        missing_fields = [json.dumps({k: v for k, v in good.items() if k != required})
                          for required in ("team_name", "timestamp", "temperature")]
        cases = [b'not json', b'[]', b'null', b'\xff', b'{"temperature": NaN}', b'[' * 2000,
                 json.dumps(good).encode('utf-16'), json.dumps(good).encode('utf-32'),
                 json.dumps({**good, "temperature": True}), json.dumps({**good, "temperature": "25"}),
                 json.dumps({**good, "temperature": 23.456}), json.dumps({**good, "temperature": float("inf")}),
                 json.dumps({**good, "team_name": "unknown"}), json.dumps({**good, "team_name": []}),
                 json.dumps({**good, "timestamp": "2026-11-16T12:00:00"}),
                 json.dumps({**good, "timestamp": "2026-11-16T12:00:00.000000Z"}),
                 json.dumps({**good, "timestamp": "2026-02-30T12:00:00.000000"}),
                 json.dumps({**good, "timestamp": "2026-11-16T12:00:00.123"}),
                 json.dumps({**good, "humidity": 101}), json.dumps({**good, "humidity": -1}),
                 json.dumps({**good, "humidity": 65.55}), json.dumps({**good, "humidity": None}),
                 json.dumps({**good, "illumination": 12.5}), json.dumps({**good, "illumination": True}),
                 json.dumps({**good, "illumination": -1}), 'x' * 16385]
        cases.extend(missing_fields)
        for raw in cases:
            with self.subTest(raw=str(raw)[:100]):
                self.assertEqual(self.store.ingest(raw, now=self.now)["status"], "rejected")
        self.assertEqual(self.add()["status"], "accepted")
        dash = self.store.dashboard(self.now)
        self.assertEqual(dash["counters"]["valid"], 1)
        self.assertEqual(dash["counters"]["invalid"], len(cases))
        health = self.client.get("/health")
        self.assertEqual((health.status_code, health.mimetype, health.get_json()), (200, "application/json", {"status": "ok"}))
        self.assertEqual(self.client.get("/api/health").get_json()["status"], "ok")

    def test_stats_window_latest_and_offline_are_measurement_time_based(self):
        self.add(value=20, ago=1800)
        self.add(value=26, ago=60)
        self.add(value=100, ago=86401)
        blue = self.store.dashboard(self.now)["sensors"][0]
        self.assertEqual(blue["temperature"], 26)
        self.assertEqual(blue["stats_24h"]["count"], 2)
        self.assertEqual(blue["stats_24h"]["average"], 23)
        self.assertEqual(blue["total_count"], 3)
        self.assertEqual(blue["status"], "online")
        self.assertIsNone(blue["alert"])
        # Replayed old data is received now but must still be stale.
        self.add("red", 35, ago=500)
        red = next(s for s in self.store.dashboard(self.now)["sensors"] if s["id"] == "red")
        self.assertEqual(red["status"], "offline")
        self.assertEqual(red["alert"], "high")
        self.assertEqual(self.store.dashboard(self.now + 500)["sensors"][0]["status"], "offline")

    def test_threshold_boundaries_and_waiting(self):
        self.add(value=self.config.temperature_min)
        self.add("red", self.config.temperature_max)
        self.add("green", self.config.temperature_min - .01)
        sensors = self.store.dashboard(self.now)["sensors"]
        self.assertIsNone(sensors[0]["alert"])
        self.assertIsNone(sensors[1]["alert"])
        self.assertEqual(sensors[2]["alert"], "low")
        self.assertEqual(sensors[3]["status"], "waiting")
        self.assertIsNone(sensors[3]["temperature"])

    def test_public_monitor_offline_boundary_is_130_seconds(self):
        self.assertEqual(self.config.offline_seconds, 130)
        now = 1700000000.0
        self.store.ingest(message(self.config, "white", 23.25, now - 130), now=now, topic="ite26/white")
        def white(at):
            return next(s for s in self.store.dashboard(at)["sensors"] if s["id"] == "white")
        self.assertEqual(white(now)["status"], "online")
        self.assertEqual(white(now + .001)["status"], "offline")
        self.store.ingest(message(self.config, "white", 24, now + 1), now=now + 1, topic="ite26/white")
        self.assertEqual(white(now + 1)["status"], "online")
        self.assertEqual(self.store.dashboard(now + 1)["export"]["pending"], 0)

    def test_deduplication_and_restart_persistence(self):
        self.add()
        self.assertEqual(self.add()["status"], "duplicate")
        restored = Store(self.config)
        dash = restored.dashboard(self.now)
        self.assertEqual(dash["counters"]["valid"], 1)
        self.assertEqual(dash["counters"]["duplicates"], 1)
        self.assertEqual(dash["export"]["pending"], 1)
        self.assertEqual(dash["sensors"][0]["temperature"], 23.25)

    def test_api_auth_filters_pagination_csv_and_bad_queries(self):
        self.assertEqual(self.client.post("/api/ingest", data=self.raw()).status_code, 401)
        response = self.client.post("/api/ingest", data=self.raw(), headers={"Authorization": "Bearer test-only-token"})
        self.assertEqual(response.status_code, 201)
        self.add("red", 25, ago=10)
        result = self.client.get("/api/measurements?sensor=blue&limit=1").get_json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["rows"][0]["sensor_id"], "blue")
        response = self.client.get("/api/export.csv?sensor=blue&hours=24")
        self.assertEqual(response.status_code, 200)
        content = response.data.decode("utf-8-sig")
        self.assertIn("team_name,temperature_celsius,timestamp_utc", content)
        self.assertIn("blue,23.25", content)
        self.assertNotIn("red,", content)
        for query in ("hours=0", "hours=foo", "sensor=unknown", "offset=-1", "limit=1000"):
            self.assertEqual(self.client.get("/api/measurements?" + query).status_code, 400)
        self.assertEqual(self.client.post("/api/ingest", data='x'*17000, headers={"Authorization":"Bearer test-only-token"}).status_code, 413)
        self.assertEqual(self.client.get("/assets/../../.env").status_code, 404)
        self.assertEqual(self.client.get("/.env").status_code, 404)
        self.assertNotIn("PASSWORD", self.client.get("/api/dashboard").text)
        with self.client.get("/") as page:
            self.assertIn("Content-Security-Policy", page.headers)

    def test_history_preserves_extremes_and_sensor_filter(self):
        for index in range(20):
            self.add(value=20 + index / 100, ago=120 + index)
        self.add("red", 35, ago=120)
        points = self.store.history(24, "blue", self.now)
        self.assertEqual(sum(p["count"] for p in points), 20)
        self.assertTrue(all(p["sensor_id"] == "blue" for p in points))
        self.assertAlmostEqual(min(p["minimum"] for p in points), 20)
        self.assertAlmostEqual(max(p["maximum"] for p in points), 20.19)

    def test_export_failure_retries_after_restart_and_success_clears_queue(self):
        self.config.api_url = "https://customer.example/measurements"
        self.add()
        exporter = Exporter(self.store)
        with patch.object(exporter, "deliver", side_effect=URLError("offline")):
            self.assertEqual(exporter.run_once(self.now), 1)
        self.assertEqual(self.store.dashboard(self.now)["export"]["pending"], 1)
        self.assertEqual(self.store.dashboard(self.now)["counters"]["export_errors"], 1)
        restored = Exporter(Store(self.config))
        with patch.object(restored, "deliver") as deliver:
            self.assertEqual(restored.run_once(self.now + 1), 0)
            self.assertEqual(restored.run_once(self.now + 3), 1)
            deliver.assert_called_once()
        dash = self.store.dashboard(self.now)
        self.assertEqual(dash["export"]["pending"], 0)
        self.assertEqual(dash["counters"]["exported"], 1)
        self.assertIsNotNone(dash["export"]["last_success"])

    def test_jwt_refresh_repeats_same_customer_request(self):
        self.config.api_url = "https://customer.example/measurements"
        self.config.api_auth_url = "https://customer.example/login"
        self.config.api_username = "blue"
        self.config.api_password = "local-mock-password"
        exporter = Exporter(self.store)
        calls = []

        class Reply:
            status = 201

            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, *args): return b'{"token":"test-jwt"}'

        def mock_api(req, **kwargs):
            calls.append(req)
            if len(calls) == 2:
                raise HTTPError(req.full_url, 401, "expired", {}, None)
            return Reply()

        body = {"sensorUUID": "blue-temperature", "value": 23.25,
                "timestamp": "2026-11-29T10:00:00.123456Z", "status": "OK"}
        with patch("backend.integrations.urlopen", side_effect=mock_api):
            exporter.request(self.config.api_url, payload=body)
        self.assertEqual(len(calls), 4)
        self.assertEqual(json.loads(calls[-1].data), body)
        self.assertEqual(calls[-1].get_header("Authorization"), "Bearer test-jwt")
        self.assertEqual(calls[1].data, calls[-1].data)
        self.assertEqual(calls[1].get_header("Idempotency-key"), calls[-1].get_header("Idempotency-key"))

    def test_demo_configuration_cannot_use_real_database(self):
        with patch.dict(os.environ, {"DATABASE": self.config.database,
                                    "DEMO_DATABASE": self.config.database}, clear=True):
            with self.assertRaisesRegex(ValueError, "jinou databázi"):
                Config.from_env(demo=True)

    def test_tolerated_future_reading_waits_until_its_measurement_time(self):
        self.add(value=20, ago=10)
        self.add(value=24, ago=-5)
        blue = self.store.dashboard(self.now)["sensors"][0]
        self.assertEqual(blue["temperature"], 20)
        self.assertEqual(blue["stats_24h"]["count"], 1)
        blue = self.store.dashboard(self.now + 6)["sensors"][0]
        self.assertEqual(blue["temperature"], 24)
        self.assertEqual(blue["stats_24h"]["average"], 22)

    def test_demo_never_exports(self):
        self.config.demo = True
        self.config.api_url = "https://customer.example/measurements"
        self.add()
        exporter = Exporter(self.store)
        with patch.object(exporter, "deliver") as deliver:
            self.assertEqual(exporter.run_once(self.now), 0)
            deliver.assert_not_called()
        self.assertEqual(self.store.dashboard(self.now)["export"]["pending"], 0)

    def test_demo_history_seed_is_complete_persistent_and_not_repeated(self):
        self.config.demo = True
        seed(self.store)
        dash = self.store.dashboard()
        self.assertEqual(dash["counters"]["valid"], 4 * 288)
        self.assertEqual(dash["export"]["pending"], 0)
        restored = Store(self.config)
        seed(restored)
        self.assertEqual(restored.dashboard()["counters"]["valid"], 4 * 288)
        self.assertTrue(all(s["total_count"] == 288 for s in restored.dashboard()["sensors"]))

    def test_invalid_configuration_rejected(self):
        self.config.validate()
        self.config.temperature_min = 100
        self.config.temperature_max = 20
        with self.assertRaises(ValueError): self.config.validate()

    def test_canonical_customer_migration_preserves_history_and_requeues_blue_once(self):
        self.config.api_sensor_map = {'blue': {'temperature': 'canonical-blue'}}
        self.add('blue')
        self.add('red')
        with self.store.connect() as db:
            db.execute('DELETE FROM outbox')
            db.execute("INSERT INTO counters VALUES ('exported',2)")
            legacy_revision = hashlib.sha256(json.dumps(self.config.api_sensor_map['blue'], sort_keys=True).encode()).hexdigest()
            db.execute("INSERT INTO metadata VALUES ('canonical_blue_mapping',?)", (legacy_revision,))
        self.assertEqual(requeue_blue(self.store), 1)
        self.assertEqual(self.store.dashboard()['export']['pending'], 0)
        self.runtime.start()
        self.assertEqual(requeue_blue(self.store, apply=True), 0)
        dash = self.store.dashboard()
        self.assertEqual(dash['counters']['valid'], 2)
        self.assertEqual(dash['counters']['exported'], 0)
        self.assertEqual(dash['export']['pending'], 1)
        self.assertEqual(requeue_blue(Store(self.config), apply=True), 0)
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT sensor_id FROM measurements JOIN outbox ON measurements.id=outbox.measurement_id').fetchone()[0], 'blue')

    def test_sensor_limits_and_total_count_are_distinct_from_24h_statistics(self):
        next(s for s in self.config.sensors if s['id']=='red').update(temperature_min=18, temperature_max=27)
        self.add('red', 26.75)
        self.add('red', 20, ago=90000)
        red = next(s for s in self.store.dashboard(self.now)['sensors'] if s['id']=='red')
        self.assertIsNone(red['alert'])
        self.assertEqual(red['limits'], {'min':18, 'max':27})
        self.assertEqual(red['total_count'], 2)
        self.assertEqual(red['stats_24h']['count'], 1)

    def test_mqtt_subscriptions_reconnect_states_and_topic_validation(self):
        self.config.mqtt_host = "broker.local"
        client = Mock()
        client.subscribe.return_value = (0, 1)
        with patch("paho.mqtt.client.Client", return_value=client):
            self.runtime.start_mqtt()
        reason = Mock(is_failure=False)
        client.on_connect(client, None, None, reason, None)
        self.assertEqual(self.runtime.mqtt_status, "subscribing")
        topics = client.subscribe.call_args.args[0]
        self.assertEqual({t[0] for t in topics}, {"ite26/blue", "ite26/green", "ite26/red", "ite26/white"})
        client.on_subscribe(client, None, 1, [reason], None)
        self.assertEqual(self.runtime.mqtt_status, "connected")
        msg = Mock(payload=self.raw().encode(), topic="ite26/red", qos=1, mid=42)
        client.on_message(client, None, msg)
        self.assertEqual(self.store.dashboard()["counters"]["invalid"], 1)
        self.assertEqual(self.store.dashboard()["counters"]["valid"], 0)
        client.ack.assert_called_once_with(42, 1)
        msg.topic = "other/blue"
        client.on_message(client, None, msg)
        self.assertEqual(self.store.dashboard()["counters"]["invalid"], 2)
        msg.topic = "ite26/blue"
        client.on_message(client, None, msg)
        self.assertEqual(self.store.dashboard()["counters"]["valid"], 1)
        client.on_disconnect(client, None, None, reason, None)
        self.assertEqual(self.runtime.mqtt_status, "disconnected")
        client.on_connect(client, None, None, reason, None)
        client.on_subscribe(client, None, 1, [reason], None)
        self.assertEqual(self.runtime.mqtt_status, "connected")

    def test_mqtt_storage_failure_does_not_ack_uncommitted_measurement(self):
        self.config.mqtt_host = "broker.local"
        client = Mock()
        with patch("paho.mqtt.client.Client", return_value=client):
            self.runtime.start_mqtt()
        msg = Mock(payload=self.raw().encode(), topic="ite26/blue", qos=1, mid=42)
        with patch.object(self.store, "ingest", side_effect=OSError("disk full")), patch.object(self.runtime, "background") as background, self.assertLogs("backend.integrations", level="ERROR"):
            client.on_message(client, None, msg)
        client.ack.assert_not_called()
        client.disconnect.assert_called_once()
        background.assert_called_once()


if __name__ == "__main__":
    unittest.main()
