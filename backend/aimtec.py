"""Aimtec EnviServer v2: separate owned sensors for each MQTT source/quantity.

The customer's seeded demo sensors remain untouched. UUID mappings are cached in
SQLite and rediscovered by name after database restore, avoiding duplicate sensors.
"""
from datetime import datetime, timezone


class AimtecAdapter:
    TYPES = {"temperature": "TEMPERATURE", "humidity": "HUMIDITY", "illumination": "ILLUMINATION"}

    def __init__(self, store, request, team_uuid):
        self.store = store
        self.config = store.config
        self.request = request
        self.team_uuid = team_uuid
        self.sensors = None
        self.prepared = {}

    def sensor_uuid(self, source, quantity):
        c = self.config
        key = f"aimtec:{c.api_sensors_url}:{c.api_username}:{c.api_sensor_prefix}:{source}:{quantity}"
        if key in self.prepared:
            return self.prepared[key]
        with self.store.connect() as db:
            saved = db.execute("SELECT value FROM metadata WHERE name=?", (key,)).fetchone()
        if self.sensors is None:
            self.sensors = self.request(c.api_sensors_url, expect_json=True)
            if not isinstance(self.sensors, list) or not all(isinstance(s, dict) for s in self.sensors):
                self.sensors = None
                raise ValueError("Aimtec sensor list must be an array")
        team = self.team_uuid()
        if not team:
            raise ValueError("Aimtec login did not identify the owning team")
        name = f"{c.api_sensor_prefix} / {source} / {quantity}"
        if quantity == "temperature":
            limits = {"minValue": c.temperature_min, "maxValue": c.temperature_max}
        elif quantity == "humidity":
            limits = {"minValue": 0, "maxValue": 100}
        else:
            limits = {"minValue": 0}
        matches = [s for s in self.sensors if s.get("name") == name and s.get("teamUUID") == team
                   and s.get("sensorType") == self.TYPES[quantity]]
        if saved:
            matches.sort(key=lambda sensor: sensor.get("sensorUUID") != saved["value"])
        if matches:
            sensor = matches[0]
            if any(sensor.get(k) != value for k, value in limits.items()):
                # Only our own namespaced sensors are eligible; seeded and
                # other-team sensors are never changed.
                updated = self.request(c.api_sensors_url + "/" + sensor["sensorUUID"],
                                       payload=limits, method="PATCH", expect_json=True)
                if not isinstance(updated, dict) or updated.get("sensorUUID") != sensor.get("sensorUUID"):
                    raise ValueError("Invalid Aimtec sensor update response")
                sensor.update(updated)
        else:
            body = {"name": name, "sensorType": self.TYPES[quantity], "teamUUID": team,
                    "location": f"MQTT ite26/{source}; collected by {c.api_username}"}
            body.update(limits)
            try:
                sensor = self.request(c.api_sensors_url, payload=body, expect_json=True)
                if not isinstance(sensor, dict) or not isinstance(sensor.get("sensorUUID"), str) or not sensor["sensorUUID"]:
                    raise ValueError("Invalid Aimtec sensor response")
            except Exception:
                # The server may have created it before the reply was lost.
                # Re-list sensors on retry rather than creating a duplicate.
                self.sensors = None
                raise
            self.sensors.append(sensor)
        uuid = sensor.get("sensorUUID")
        if not isinstance(uuid, str) or not uuid:
            raise ValueError("Aimtec sensor response is missing its UUID")
        with self.store.connect() as db:
            db.execute("INSERT INTO metadata(name,value) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (key, uuid))
            self.store.event("export", f"Zákaznický senzor připraven: {name}.", db=db)
        self.prepared[key] = uuid
        return uuid

    @staticmethod
    def timestamp(row):
        return datetime.fromtimestamp(row["measured_at"], timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    def payloads(self, row):
        stamp = self.timestamp(row)
        for quantity in self.TYPES:
            if row[quantity] is not None:
                yield {"sensorUUID": self.sensor_uuid(row["sensor_id"], quantity),
                       "value": row[quantity], "timestamp": stamp, "status": "OK"}
