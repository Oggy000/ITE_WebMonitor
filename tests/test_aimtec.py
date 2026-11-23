import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from backend.config import Config
from backend.demo import message
from backend.integrations import Exporter
from backend.store import Store


class Reply:
    status = 200

    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, *args):
        return json.dumps(self.data).encode()


class AimtecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(database=str(Path(self.tmp.name) / "test.sqlite3"), api_format="aimtec",
                             api_url="https://customer.example/api/measurements",
                             api_sensors_url="https://customer.example/api/sensors",
                             api_auth_url="https://customer.example/api/auth/login",
                             api_username="blue", api_password="test-only-password")
        self.store = Store(self.config)
        self.calls = []
        self.sensors = []
        self.saved = {}
        self.login_count = 0
        self.expire_next = False
        self.fail_humidity = False
        self.lose_sensor_response = False

    def tearDown(self):
        self.tmp.cleanup()

    def api(self, req, **kwargs):
        payload = json.loads(req.data) if req.data else None
        self.calls.append((req.full_url, req.get_method(), payload, req.headers))
        if req.full_url.endswith("/auth/login"):
            self.assertEqual(payload, {"username": "blue", "password": "test-only-password"})
            self.login_count += 1
            return Reply({"token": "jwt-" + str(self.login_count), "team": {"teamUUID": "own-blue-team"}})
        self.assertIn("Authorization", req.headers)
        if req.full_url.endswith("/sensors"):
            if req.get_method() == "GET":
                return Reply(self.sensors.copy())
            self.assertEqual(payload["teamUUID"], "own-blue-team")
            sensor = {**payload, "sensorUUID": "remote-" + str(len(self.sensors) + 1)}
            self.sensors.append(sensor)
            if self.lose_sensor_response:
                self.lose_sensor_response = False
                raise URLError("reply lost after sensor creation")
            return Reply(sensor)
        if req.full_url.endswith("/measurements"):
            self.assertEqual(set(payload), {"sensorUUID", "value", "timestamp", "status"})
            self.assertEqual(payload["status"], "OK")
            self.assertTrue(payload["timestamp"].endswith("Z"))
            if self.expire_next:
                self.expire_next = False
                raise HTTPError(req.full_url, 401, "expired", {}, None)
            sensor = next(s for s in self.sensors if s["sensorUUID"] == payload["sensorUUID"])
            if self.fail_humidity and sensor["sensorType"] == "HUMIDITY":
                raise HTTPError(req.full_url, 503, "offline", {}, None)
            self.saved[(payload["sensorUUID"], payload["timestamp"])] = payload
            return Reply(payload)
        raise AssertionError(req.full_url)

    def add(self, source="blue", extra=False, ago=1):
        stamp = round(time.time() - ago, 6)
        raw = json.loads(message(self.config, source, 24.25, stamp))
        if extra:
            raw.update(humidity=55.5, illumination=120)
        self.assertEqual(self.store.ingest(json.dumps(raw))["status"], "accepted")

    def test_exact_payloads_optional_quantities_and_jwt_refresh(self):
        self.add(extra=True)
        self.expire_next = True
        exporter = Exporter(self.store)
        with patch("backend.integrations.urlopen", side_effect=self.api):
            exporter.run_once()
        self.assertEqual(self.login_count, 2)
        self.assertEqual(len(self.sensors), 3)
        self.assertEqual(len(self.saved), 3)
        self.assertEqual({s["sensorType"] for s in self.sensors}, {"TEMPERATURE", "HUMIDITY", "ILLUMINATION"})
        self.assertEqual(self.store.dashboard()["counters"]["exported"], 1)
        self.assertEqual(self.store.dashboard()["export"]["pending"], 0)

    def test_sources_stay_separate_under_own_team(self):
        for source in ("blue", "red", "green", "white"):
            self.add(source)
        with patch("backend.integrations.urlopen", side_effect=self.api):
            Exporter(self.store).run_once()
        self.assertEqual(len(self.sensors), 4)
        self.assertEqual(len({s["sensorUUID"] for s in self.sensors}), 4)
        self.assertEqual({s["teamUUID"] for s in self.sensors}, {"own-blue-team"})
        self.assertEqual({s["name"] for s in self.sensors}, {f"ITE26 / {team} / temperature" for team in ("blue", "red", "green", "white")})

    def test_sensor_mapping_survives_restart_and_is_rediscoverable(self):
        self.add()
        with patch("backend.integrations.urlopen", side_effect=self.api):
            Exporter(self.store).run_once()
            self.add(ago=2)
            Exporter(Store(self.config)).run_once()
        self.assertEqual(len(self.sensors), 1)
        with self.store.connect() as db:
            db.execute("DELETE FROM metadata WHERE name LIKE 'aimtec:%'")
        self.add(ago=3)
        with patch("backend.integrations.urlopen", side_effect=self.api):
            Exporter(self.store).run_once()
        self.assertEqual(len(self.sensors), 1)
        self.assertEqual(len(self.saved), 3)

    def test_partial_failure_keeps_entire_message_queued(self):
        self.add(extra=True)
        self.fail_humidity = True
        now = time.time()
        with patch("backend.integrations.urlopen", side_effect=self.api):
            Exporter(self.store).run_once(now)
        self.assertEqual(self.store.dashboard()["export"]["pending"], 1)
        self.assertEqual(self.store.dashboard()["counters"]["exported"], 0)
        self.assertEqual(len(self.saved), 1)
        self.fail_humidity = False
        with patch("backend.integrations.urlopen", side_effect=self.api):
            Exporter(Store(self.config)).run_once(now + 3)
        self.assertEqual(self.store.dashboard()["export"]["pending"], 0)
        self.assertEqual(self.store.dashboard()["counters"]["exported"], 1)
        self.assertEqual(len(self.saved), 3)
        temperatures = [c for c in self.calls if c[0].endswith('/measurements') and c[2]["value"] == 24.25]
        self.assertEqual(temperatures[0][2], temperatures[1][2])
        self.assertEqual(temperatures[0][3]["Idempotency-key"], temperatures[1][3]["Idempotency-key"])

    def test_missing_aimtec_configuration_rejected(self):
        self.config.validate()
        self.config.api_password = ""
        with self.assertRaises(ValueError):
            self.config.validate()

    def test_lost_sensor_creation_response_does_not_register_twice(self):
        self.add()
        self.lose_sensor_response = True
        exporter = Exporter(self.store)
        now = time.time()
        with patch("backend.integrations.urlopen", side_effect=self.api):
            exporter.run_once(now)
            self.assertEqual(self.store.dashboard()["export"]["pending"], 1)
            exporter.run_once(now + 3)
        self.assertEqual(len(self.sensors), 1)
        self.assertEqual(self.store.dashboard()["export"]["pending"], 0)
        self.assertEqual(len([c for c in self.calls if c[0].endswith('/sensors') and c[1] == 'POST']), 1)


if __name__ == "__main__":
    unittest.main()
