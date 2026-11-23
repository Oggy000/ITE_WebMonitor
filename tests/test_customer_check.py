import contextlib
import io
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from backend.check_customer import main
from backend.config import Config
from backend.demo import message
from backend.store import Store


class CustomerCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(database=str(Path(self.tmp.name) / "test.sqlite3"), api_format="aimtec",
                             api_url="https://customer.example/api/measurements",
                             api_auth_url="https://customer.example/api/auth/login",
                             api_sensors_url="https://customer.example/api/sensors",
                             api_username="blue", api_password="test-only-password", api_min_interval=0)
        self.store = Store(self.config)
        self.stamp = round(time.time() - 1, 6)
        raw = json.loads(message(self.config, "blue", 24.25, self.stamp))
        raw.update(humidity=55.5, illumination=100)
        self.store.ingest(json.dumps(raw))
        self.exporter = Mock()
        self.exporter.token = "mock-jwt"
        self.exporter.aimtec.sensor_uuid.return_value = "blue-temperature-uuid"
        self.timestamp = datetime.fromtimestamp(self.stamp, timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    def tearDown(self):
        self.tmp.cleanup()

    def run_command(self, args):
        with patch('backend.check_customer.load_env'), patch('backend.check_customer.Config.from_env', return_value=self.config), patch('backend.check_customer.Exporter', return_value=self.exporter), patch('sys.argv', ['check_customer'] + args), contextlib.redirect_stdout(io.StringIO()) as output:
            main()
        return output.getvalue()

    def test_verification_sends_only_temperature_and_keeps_original_queue(self):
        self.exporter.request.side_effect = [
            {"status": "UP", "version": "2.0.3"},
            None,
            {"sensorUUID": "blue-temperature-uuid", "value": 24.25, "timestamp": self.timestamp, "status": "OK"}
        ]
        output = self.run_command(['--send-one'])
        writes = [call for call in self.exporter.request.call_args_list if 'payload' in call.kwargs]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0].kwargs['payload'], {"sensorUUID": "blue-temperature-uuid", "value": 24.25, "timestamp": self.timestamp, "status": "OK"})
        self.exporter.aimtec.sensor_uuid.assert_called_once_with('blue', 'temperature')
        lookup = self.exporter.request.call_args_list[-1].args[0]
        self.assertIn('timestamp=' + self.timestamp, lookup)
        self.assertNotIn('%3A', lookup)
        self.assertTrue(json.loads(output.splitlines()[-1])['export_verified'])
        self.assertEqual(self.store.dashboard()['export']['pending'], 1)
        self.assertEqual(self.store.dashboard()['counters']['exported'], 0)

    def test_default_check_does_not_write_any_measurement_or_sensor(self):
        self.exporter.request.return_value = {"status": "UP", "version": "2.0.3"}
        self.run_command([])
        self.exporter.request.assert_called_once()
        self.assertNotIn('payload', self.exporter.request.call_args.kwargs)
        self.exporter.aimtec.sensor_uuid.assert_not_called()
        self.assertEqual(self.store.dashboard()['export']['pending'], 1)


if __name__ == '__main__':
    unittest.main()
