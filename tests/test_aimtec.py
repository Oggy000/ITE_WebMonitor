import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from backend.config import Config
from backend.demo import message
from backend.integrations import Exporter
from backend.store import Store


class Reply:
    status = 200

    def __init__(self, data): self.data = data
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, *args): return json.dumps(self.data).encode()


class AimtecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        mapping = {'blue': {'temperature':'blue-temperature', 'humidity':'blue-humidity', 'illumination':'blue-illumination'}}
        self.config = Config(database=str(Path(self.tmp.name) / 'test.sqlite3'), 
                             api_url='https://customer.example/api/measurements',
                             api_sensors_url='https://customer.example/api/sensors',
                             api_auth_url='https://customer.example/api/auth/login',
                             api_username='blue', api_password='test-only-password', api_sensor_map=mapping,
                             api_min_interval=0)
        self.store = Store(self.config)
        self.calls, self.saved, self.alerts = [], {}, {}
        self.sensors = [dict(sensorUUID=uuid, sensorType={'temperature':'TEMPERATURE', 'humidity':'HUMIDITY', 'illumination':'ILLUMINATION'}[q], teamUUID='own-blue-team', name=source + '/' + q,
                             minValue={'temperature':17.5, 'humidity':30, 'illumination':100}[q],
                             maxValue={'temperature':26.5, 'humidity':70, 'illumination':1000}[q])
                        for source, fields in mapping.items() for q, uuid in fields.items()]
        self.login_count = 0
        self.expire_next = self.fail_humidity = self.fail_alerts = False

    def tearDown(self): self.tmp.cleanup()

    def api(self, req, **kwargs):
        payload = json.loads(req.data) if req.data else None
        self.calls.append((req.full_url, req.get_method(), payload, req.headers))
        if req.full_url.endswith('/auth/login'):
            self.assertEqual(payload, {'username':'blue', 'password':'test-only-password'})
            self.login_count += 1
            return Reply({'token':'jwt-' + str(self.login_count), 'team':{'teamUUID':'own-blue-team'}})
        self.assertIn('Authorization', req.headers)
        if req.full_url.endswith('/sensors'):
            self.assertEqual(req.get_method(), 'GET', 'Export must never modify the customer registry')
            return Reply(self.sensors.copy())
        if req.full_url.endswith('/measurements'):
            self.assertEqual(set(payload), {'sensorUUID', 'value', 'timestamp', 'status'})
            self.assertEqual(payload['status'], 'OK')
            self.assertTrue(payload['timestamp'].endswith('Z'))
            if self.expire_next:
                self.expire_next = False
                raise HTTPError(req.full_url, 401, 'expired', {}, None)
            if self.fail_humidity and payload['sensorUUID'] == 'blue-humidity':
                raise HTTPError(req.full_url, 503, 'offline', {}, None)
            self.saved[(payload['sensorUUID'], payload['timestamp'])] = payload
            return Reply(payload)
        if req.full_url.endswith('/alerts'):
            self.assertEqual(set(payload), {'sensorUUID', 'value', 'timestamp'})
            if self.fail_alerts: raise HTTPError(req.full_url, 503, 'offline', {}, None)
            self.alerts[(payload['sensorUUID'], payload['timestamp'])] = payload
            return Reply(payload)
        raise AssertionError(req.full_url)

    def add(self, source='blue', extra=False, ago=1, value=24.25):
        raw = json.loads(message(self.config, source, value, round(time.time() - ago, 6)))
        if extra: raw.update(humidity=55.5, illumination=120)
        result = self.store.ingest(json.dumps(raw))
        self.assertEqual(result['status'], 'accepted')
        return result['id']

    def test_existing_blue_sensors_exact_payloads_optional_values_and_jwt_refresh(self):
        self.add(extra=True)
        self.expire_next = True
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once()
        self.assertEqual(self.login_count, 2)
        self.assertEqual({r['sensorUUID'] for r in self.saved.values()}, {'blue-temperature', 'blue-humidity', 'blue-illumination'})
        self.assertEqual(self.store.dashboard()['export']['pending'], 0)
        self.assertEqual(self.store.dashboard()['counters']['exported'], 1)

    def test_all_sources_are_stored_but_only_blue_values_are_exported(self):
        for source in ('blue', 'red', 'green', 'white'): self.add(source, extra=True)
        self.assertEqual(self.store.dashboard()['export']['pending'], 1)
        before = json.dumps(self.sensors)
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once()
        self.assertEqual(len(self.saved), 3)
        self.assertEqual(json.dumps(self.sensors), before)
        self.assertEqual({r['sensorUUID'] for r in self.saved.values()}, {'blue-temperature','blue-humidity','blue-illumination'})
        dash = self.store.dashboard()
        self.assertEqual(dash['counters']['valid'], 4)
        self.assertEqual(dash['counters']['exported'], 1)
        self.assertTrue(all(s['total_count'] == 1 for s in dash['sensors']))

    def test_direct_export_of_another_team_cannot_make_any_http_request(self):
        exporter = Exporter(self.store)
        for source in ('red','green','white'):
            row = {'sensor_id':source}
            with patch('backend.integrations.urlopen') as http:
                with self.assertRaises(ValueError): exporter.deliver(row)
                with self.assertRaises(ValueError): exporter.aimtec.sensor_uuid(source,'temperature')
                http.assert_not_called()

    def test_legacy_foreign_queue_is_never_sent_and_restart_removes_only_jobs(self):
        ids = {source:self.add(source) for source in ('blue','red','green','white')}
        with self.store.connect() as db:
            for source in ('red','green','white'):
                db.execute('INSERT INTO outbox(measurement_id) VALUES (?)', (ids[source],))
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once()
        self.assertEqual({r['sensorUUID'] for r in self.saved.values()}, {'blue-temperature'})
        self.assertEqual(self.store.dashboard()['counters']['exported'], 1)
        restored = Store(self.config)
        self.assertEqual(restored.dashboard()['export']['pending'], 0)
        self.assertEqual(restored.dashboard()['counters']['valid'], 4)
        self.assertTrue(all(s['total_count']==1 for s in restored.dashboard()['sensors']))

    def test_configuration_rejects_a_non_blue_customer_mapping(self):
        self.config.api_sensor_map['red'] = {'temperature':'red-target'}
        with self.assertRaises(ValueError): self.config.validate()

    def test_missing_mapping_keeps_reading_queued_and_does_not_create_a_sensor(self):
        self.config.api_sensor_map['blue']['temperature'] = ''
        self.add('blue')
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once()
        self.assertEqual(len(self.saved), 0)
        self.assertEqual(self.store.dashboard()['export']['pending'], 1)
        self.assertTrue(any('Chybí přiřazení blue/temperature' in e['message'] for e in self.store.dashboard()['events']))
        self.assertEqual(self.calls, [])

    def test_wrong_type_foreign_owner_and_deleted_sensor_never_receive_values(self):
        for mistake in ('type', 'owner', 'deleted'):
            with self.subTest(mistake=mistake):
                self.add(ago={'type':1,'owner':2,'deleted':3}[mistake])
                original = self.sensors.copy()
                if mistake == 'deleted': self.sensors = [s for s in self.sensors if s['sensorUUID'] != 'blue-temperature']
                else:
                    self.sensors = [dict(s) for s in self.sensors]
                    self.sensors[0]['sensorType' if mistake == 'type' else 'teamUUID'] = 'WRONG'
                with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once()
                self.assertEqual(len(self.saved), 0)
                self.sensors = original

    def test_old_database_uuid_cache_cannot_override_explicit_mapping(self):
        self.add()
        with self.store.connect() as db:
            db.execute("INSERT INTO metadata VALUES ('aimtec:https://customer.example/api/sensors:blue:ITE26:blue:temperature','obsolete-duplicate')")
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once()
        self.assertEqual(next(iter(self.saved.values()))['sensorUUID'], 'blue-temperature')

    def test_partial_failure_keeps_entire_message_queued_after_restart(self):
        self.add(extra=True)
        self.fail_humidity = True
        now = time.time()
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once(now)
        self.assertEqual(self.store.dashboard()['export']['pending'], 1)
        self.assertEqual(len(self.saved), 1)
        self.fail_humidity = False
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(Store(self.config)).run_once(now + 3)
        self.assertEqual(len(self.saved), 3)
        self.assertEqual(self.store.dashboard()['export']['pending'], 0)
        temperatures = [c for c in self.calls if c[0].endswith('/measurements') and c[2]['sensorUUID'] == 'blue-temperature']
        self.assertEqual(temperatures[0][2], temperatures[1][2])
        self.assertEqual(temperatures[0][3]['Idempotency-key'], temperatures[1][3]['Idempotency-key'])

    def test_recent_readings_precede_backlog_without_losing_history(self):
        self.add(ago=3600, value=21)
        self.add(ago=3500, value=22)
        self.add(ago=1, value=23)
        with patch('backend.integrations.urlopen', side_effect=self.api):
            exporter = Exporter(self.store)
            exporter.run_once(limit=1)
            self.assertEqual([m['value'] for m in self.saved.values()], [23])
            self.assertEqual(self.store.dashboard()['export']['pending'], 2)
            exporter.run_once()
        self.assertEqual({m['value'] for m in self.saved.values()}, {21,22,23})

    def test_out_of_range_produces_measurement_and_alert(self):
        self.add('blue', value=28)
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once()
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(len(self.alerts), 1)
        m = next(iter(self.saved.values()))
        self.assertEqual(next(iter(self.alerts.values())), {k:m[k] for k in ('sensorUUID','value','timestamp')})

    def test_live_reading_arriving_during_backfill_goes_next(self):
        self.add(ago=7200, value=21)
        self.add(ago=3600, value=22)
        exporter = Exporter(self.store)
        def api_with_new_reading(request, **kwargs):
            result = self.api(request, **kwargs)
            if request.full_url == self.config.api_url and len(self.saved) == 1:
                self.add(ago=0, value=24)
            return result
        with patch('backend.integrations.urlopen', side_effect=api_with_new_reading):
            self.assertEqual(exporter.run_once(), 3)
        self.assertEqual([p['value'] for p in self.saved.values()], [22, 24, 21])

    def test_mqtt_time_is_preserved_in_web_measurements_and_alerts(self):
        for stamp in ('2026-07-10T14:59:42.129011', '2026-11-29T14:59:42.129011'):
            # Oba časy jsou v UTC, i když se místní letní a zimní čas liší.
            raw = json.dumps(dict(team_name='blue', temperature=126, timestamp=stamp))
            self.assertEqual(self.store.ingest(raw, topic='ite26/blue')['status'], 'accepted')
            with patch('backend.integrations.urlopen', side_effect=self.api):
                Exporter(self.store).run_once()
            key = ('blue-temperature', stamp + 'Z')
            self.assertEqual(self.saved[key]['value'], 126)
            self.assertEqual(self.alerts[key]['value'], 126)
            instant = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).timestamp()
            blue = self.store.dashboard(instant)['sensors'][0]
            self.assertEqual(blue['last_measured_at'], stamp + 'Z')
            self.assertEqual(blue['alert'], 'high')

    def test_school_warnings_and_large_integer_do_not_discard_valid_measurement(self):
        now = time.time()
        raw = json.loads(message(self.config, 'blue', 126, now + 3600))
        raw.update(illumination=2**63+1, extra=True)
        self.assertEqual(self.store.ingest(json.dumps(raw), now=now)['status'], 'accepted')
        dash = self.store.dashboard(now+3601)
        self.assertEqual(dash['counters']['invalid'], 0)
        self.assertEqual(dash['sensors'][0]['illumination'], raw['illumination'])
        self.assertIn('DS18B20', dash['events'][0]['message'])
        self.assertIn('Čas', dash['events'][0]['message'])
        self.assertIn('neznámé', dash['events'][0]['message'])
        with patch('backend.integrations.urlopen', side_effect=self.api):
            Exporter(self.store).run_once()
        self.assertEqual(self.saved[('blue-illumination', raw['timestamp']+'Z')]['value'], raw['illumination'])

    def test_only_blue_alerts_exported_while_other_alerts_stay_local(self):
        next(s for s in self.config.sensors if s['id'] == 'red').update(temperature_min=18, temperature_max=27)
        self.add('red', value=31)
        self.add('white', value=28)
        self.add('green', value=30)
        self.add('blue', value=26.75)
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once()
        self.assertEqual({a['sensorUUID'] for a in self.alerts.values()}, {'blue-temperature'})

    def test_alert_failure_keeps_message_until_alert_delivered(self):
        self.add(value=28)
        self.fail_alerts = True
        now = time.time()
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once(now)
        self.assertEqual(self.store.dashboard()['export']['pending'], 1)
        self.assertEqual(self.store.dashboard()['counters']['exported'], 0)
        self.fail_alerts = False
        with patch('backend.integrations.urlopen', side_effect=self.api): Exporter(self.store).run_once(now+3)
        self.assertEqual(len(self.alerts), 1)
        self.assertEqual(self.store.dashboard()['export']['pending'], 0)

    def test_optional_quantities_use_customer_limits_and_send_alerts(self):
        raw = json.loads(message(self.config, 'blue', 24.25, time.time() - 1))
        raw.update(humidity=80, illumination=50)
        self.store.ingest(json.dumps(raw))
        with patch('backend.integrations.urlopen', side_effect=self.api):
            Exporter(self.store).run_once()
        self.assertEqual(len(self.saved), 3)
        self.assertEqual({alert['sensorUUID'] for alert in self.alerts.values()},
                         {'blue-humidity', 'blue-illumination'})
        self.assertEqual(self.store.dashboard()['export']['pending'], 0)

    def test_customer_limits_override_local_limits_for_export_alerts(self):
        self.sensors[0].update(minValue=20, maxValue=22)
        self.add(value=23)
        with patch('backend.integrations.urlopen', side_effect=self.api):
            Exporter(self.store).run_once()
        self.assertEqual(len(self.alerts), 1)
        self.assertIsNone(self.store.dashboard()['sensors'][0]['alert'])

    def test_exact_customer_boundaries_do_not_create_alerts(self):
        for index, value in enumerate((17.5, 26.5)):
            raw = json.loads(message(self.config, 'blue', value, time.time() - index - 1))
            raw.update(humidity=(30, 70)[index], illumination=(100, 1000)[index])
            self.store.ingest(json.dumps(raw))
        with patch('backend.integrations.urlopen', side_effect=self.api):
            Exporter(self.store).run_once()
        self.assertEqual(len(self.saved), 6)
        self.assertEqual(len(self.alerts), 0)

    def test_missing_optional_mapping_does_not_silently_drop_quantity(self):
        del self.config.api_sensor_map['blue']['humidity']
        self.add(extra=True)
        with patch('backend.integrations.urlopen', side_effect=self.api):
            Exporter(self.store).run_once()
        self.assertEqual(len(self.saved), 0)
        self.assertEqual(self.store.dashboard()['export']['pending'], 1)

    def test_rate_limit_pauses_entire_queue_and_survives_restart(self):
        self.add(ago=1)
        self.add(ago=2)
        now = time.time()
        with patch.object(Exporter, 'deliver', side_effect=HTTPError(self.config.api_url,429,'limited',{'Retry-After':'45'},None)) as send:
            self.assertEqual(Exporter(self.store).run_once(now), 1)
            self.assertEqual(send.call_count, 1)
        restored = Exporter(Store(self.config))
        with patch.object(restored, 'deliver') as send:
            self.assertEqual(restored.run_once(now + 44), 0)
            send.assert_not_called()
            self.assertEqual(restored.run_once(now + 46), 2)
        self.assertEqual(self.store.dashboard()['export']['pending'], 0)


if __name__ == '__main__': unittest.main()
