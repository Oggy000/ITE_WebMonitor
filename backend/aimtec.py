"""Přiřazení veličin Blue k existujícím Aimtec senzorům a jejich mezím."""
import math
from .validation import iso_time


class SensorMappingError(ValueError):
    pass


class AimtecAdapter:
    TYPES = {"temperature": "TEMPERATURE", "humidity": "HUMIDITY", "illumination": "ILLUMINATION"}

    def __init__(self, store, request, team_uuid):
        self.config = store.config
        self.request = request
        self.team_uuid = team_uuid
        self.sensors = None

    def sensor_uuid(self, source, quantity):
        if source != "blue":
            raise SensorMappingError("Do Aimtec se smí odesílat pouze vlastní senzor Blue.")
        uuid = self.config.api_sensor_map.get(source, {}).get(quantity)
        if not uuid:
            raise SensorMappingError(f"Chybí přiřazení {source}/{quantity}; měření zůstává ve frontě.")
        if self.sensors is None:
            sensors = self.request(self.config.api_sensors_url, expect_json=True)
            if not isinstance(sensors, list) or not all(isinstance(s, dict) for s in sensors):
                raise SensorMappingError("Registr zákaznických senzorů má neplatný formát.")
            self.sensors = {s["sensorUUID"]: s for s in sensors}
        sensor = self.sensors.get(uuid)
        if not sensor:
            raise SensorMappingError(f"Přiřazený senzor {source}/{quantity} v zákaznickém registru neexistuje.")
        if not self.team_uuid() or sensor.get("teamUUID") != self.team_uuid():
            raise SensorMappingError(f"Přiřazený senzor {source}/{quantity} nepatří přihlášenému účtu.")
        if sensor.get("sensorType") != self.TYPES[quantity]:
            raise SensorMappingError(f"Přiřazený senzor {source}/{quantity} má jiný typ veličiny.")
        for key in ("minValue", "maxValue"):
            value = sensor.get(key)
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise SensorMappingError(f"Přiřazený senzor {source}/{quantity} má neplatné limity.")
        low, high = sensor.get("minValue"), sensor.get("maxValue")
        if low is not None and high is not None and low > high:
            raise SensorMappingError(f"Přiřazený senzor {source}/{quantity} má obrácené limity.")
        return uuid

    def outside_limits(self, payload):
        sensor = self.sensors[payload["sensorUUID"]]
        value = payload["value"]
        low, high = sensor.get("minValue"), sensor.get("maxValue")
        return ((low is not None and value < low) or
                (high is not None and value > high))

    def payloads(self, row):
        # Nejdřív zkontrolujeme všechny cíle, až potom začneme odesílat.
        payloads = []
        stamp = iso_time(row["measured_at"])
        for quantity in ("temperature", "humidity", "illumination"):
            if row[quantity] is not None:
                uuid = self.sensor_uuid(row["sensor_id"], quantity)
                value = int(row[quantity]) if quantity == "illumination" else row[quantity]
                payloads.append({"sensorUUID": uuid, "value": value,
                                 "timestamp": stamp, "status": "OK"})
        return payloads
