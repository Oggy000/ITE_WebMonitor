"""Explicit MQTT source/quantity -> existing Aimtec sensor mapping.

Exporting never creates, edits, or deletes customer sensors. Registry setup is a
separate maintenance operation; SQLite caches cannot override mapping.
"""
from datetime import datetime, timezone


class SensorMappingError(ValueError):
    pass


class AimtecAdapter:
    TYPES = {"temperature": "TEMPERATURE", "humidity": "HUMIDITY", "illumination": "ILLUMINATION"}

    def __init__(self, store, request, team_uuid):
        self.config = store.config
        self.request = request
        self.team_uuid = team_uuid
        self.sensors = None
        self.prepared = {}

    def sensor_uuid(self, source, quantity):
        if source != "blue":
            raise SensorMappingError("Do Aimtec se smí odesílat pouze vlastní senzor Blue.")
        key = (source, quantity)
        if key in self.prepared:
            return self.prepared[key]
        uuid = self.config.api_sensor_map.get(source, {}).get(quantity)
        if not uuid:
            raise SensorMappingError(f"Chybí přiřazení {source}/{quantity}; měření zůstává ve frontě.")
        if self.sensors is None:
            sensors = self.request(self.config.api_sensors_url, expect_json=True)
            if not isinstance(sensors, list) or not all(isinstance(s, dict) for s in sensors):
                raise SensorMappingError("Registr zákaznických senzorů má neplatný formát.")
            self.sensors = sensors
        sensor = next((s for s in self.sensors if s.get("sensorUUID") == uuid), None)
        if not sensor:
            raise SensorMappingError(f"Přiřazený senzor {source}/{quantity} v zákaznickém registru neexistuje.")
        if not self.team_uuid() or sensor.get("teamUUID") != self.team_uuid():
            raise SensorMappingError(f"Přiřazený senzor {source}/{quantity} nepatří přihlášenému účtu.")
        if sensor.get("sensorType") != self.TYPES[quantity]:
            raise SensorMappingError(f"Přiřazený senzor {source}/{quantity} má jiný typ veličiny.")
        self.prepared[key] = uuid
        return uuid

    @staticmethod
    def timestamp(row):
        return datetime.fromtimestamp(row["measured_at"], timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    def payloads(self, row):
        # Validate every target before the first measurement is written.
        targets = [("temperature", self.sensor_uuid(row["sensor_id"], "temperature"))]
        for quantity in ("humidity", "illumination"):
            if row[quantity] is not None and quantity in self.config.api_sensor_map.get(row["sensor_id"], {}):
                targets.append((quantity, self.sensor_uuid(row["sensor_id"], quantity)))
        stamp = self.timestamp(row)
        for quantity, uuid in targets:
            yield {"sensorUUID": uuid, "value": row[quantity], "timestamp": stamp, "status": "OK"}
