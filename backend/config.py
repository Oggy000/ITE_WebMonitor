import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path=ROOT / ".env"):
    """Small .env reader; explicitly set environment variables take precedence."""
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def boolean(name, default=False):
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes")


@dataclass
class Config:
    demo: bool = False
    database: str = "data/observatory.sqlite3"
    host: str = "127.0.0.1"
    port: int = 8000
    offline_seconds: int = 130
    temperature_min: float = 17.5
    temperature_max: float = 26.5
    physical_min: float = -55
    physical_max: float = 125
    future_tolerance: int = 30
    refresh_seconds: int = 5
    mqtt_host: str = ""
    mqtt_port: int = 1883
    mqtt_topics: str = "ite26/blue,ite26/green,ite26/red,ite26/white"
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_tls: bool = False
    mqtt_ca: str = ""
    mqtt_client_id: str = ""
    api_url: str = ""
    api_format: str = "generic"
    api_sensors_url: str = ""
    api_alerts_url: str = ""
    api_sensor_map_file: str = "config/aimtec_sensors.json"
    api_sensor_map: dict = field(default_factory=dict)
    api_min_interval: float = 0.25
    api_token: str = ""
    api_username: str = ""
    api_password: str = ""
    api_auth_url: str = ""
    api_auth_user_field: str = "username"
    api_auth_password_field: str = "password"
    api_auth_token_field: str = "token"
    ingest_token: str = ""
    field_sensor: str = "team_name"
    field_value: str = "temperature"
    field_timestamp: str = "timestamp"
    timestamp_format: str = "utc_naive"
    export_field_sensor: str = "team_name"
    export_field_value: str = "temperature"
    export_field_timestamp: str = "timestamp"
    export_timestamp_format: str = "utc_naive"
    sensors: list = field(default_factory=lambda: [
        {"id": "blue", "name": "Senzor Blue", "team": "blue", "location": "Náš tým"},
        {"id": "red", "name": "Senzor Red", "team": "red", "location": "Tým Red", "temperature_min": 18, "temperature_max": 27},
        {"id": "green", "name": "Senzor Green", "team": "green", "location": "Tým Green", "temperature_min": 19, "temperature_max": 25.5},
        {"id": "white", "name": "Senzor White", "team": "white", "location": "Tým White"},
    ])

    @classmethod
    def from_env(cls, demo=False):
        config = cls(demo=demo)
        for name in cls.__dataclass_fields__:
            if name in ("demo", "sensors", "api_sensor_map"):
                continue
            value = os.getenv(name.upper())
            if value is not None:
                default = getattr(config, name)
                cast = type(default)
                setattr(config, name, boolean(name.upper()) if cast is bool else cast(value))
        config.demo = demo or boolean("DEMO_MODE")
        if config.demo:
            # Demo and real readings must never share a database or connections.
            config.database = os.getenv("DEMO_DATABASE", "data/demo.sqlite3")
        sensor_file = os.getenv("SENSORS_FILE", str(ROOT / "config/sensors.json"))
        if Path(sensor_file).exists():
            config.sensors = json.loads(Path(sensor_file).read_text())
        if config.api_format == "aimtec":
            mapping_file = Path(config.api_sensor_map_file)
            if not mapping_file.is_absolute():
                mapping_file = ROOT / mapping_file
            config.api_sensor_map = json.loads(mapping_file.read_text())
        config.validate()
        return config

    def temperature_limits(self, source):
        sensor = next(s for s in self.sensors if s["id"] == source)
        return (sensor.get("temperature_min", self.temperature_min),
                sensor.get("temperature_max", self.temperature_max))

    def validate(self):
        if not 1 <= self.port <= 65535 or not 1 <= self.mqtt_port <= 65535:
            raise ValueError("PORT a MQTT_PORT musí být 1–65535.")
        if self.offline_seconds < 1 or self.refresh_seconds < 1:
            raise ValueError("Časové intervaly musí být kladné.")
        if not all(math.isfinite(v) for v in (self.physical_min, self.physical_max, self.temperature_min, self.temperature_max)):
            raise ValueError("Teplotní limity musí být konečná čísla.")
        if self.future_tolerance < 0:
            raise ValueError("Tolerance budoucího času musí být nezáporná.")
        if not math.isfinite(self.api_min_interval) or not 0 <= self.api_min_interval <= 10:
            raise ValueError("API_MIN_INTERVAL musí být 0–10 sekund.")
        if self.api_format not in ("generic", "aimtec"):
            raise ValueError("API_FORMAT musí být generic nebo aimtec.")
        if self.api_url and self.api_format == "aimtec":
            if not all((self.api_sensors_url, self.api_auth_url, self.api_username, self.api_password)):
                raise ValueError("Aimtec export vyžaduje API_SENSORS_URL, API_AUTH_URL, API_USERNAME a API_PASSWORD.")
        if not self.physical_min <= self.temperature_min < self.temperature_max <= self.physical_max:
            raise ValueError("Neplatné teplotní limity.")
        if self.timestamp_format not in ("iso", "utc_naive", "unix", "unix_ms") or self.export_timestamp_format not in ("iso", "utc_naive", "unix", "unix_ms"):
            raise ValueError("Formát času musí být iso, utc_naive, unix nebo unix_ms.")
        if not isinstance(self.sensors, list) or not self.sensors:
            raise ValueError("Musí být definovány senzory všech týmů.")
        ids = []
        for sensor in self.sensors:
            if not all(isinstance(sensor.get(k), str) and sensor[k] for k in ("id", "name", "team", "location")):
                raise ValueError("Každý senzor vyžaduje id, name, team a location.")
            if sensor["team"] not in ("red", "green", "blue", "white"):
                raise ValueError("Neznámý tým senzoru.")
            ids.append(sensor["id"])
        if len(set(ids)) != len(ids):
            raise ValueError("Identifikátory senzorů musí být unikátní.")
        for source in ids:
            low, high = self.temperature_limits(source)
            if not all(type(v) in (int, float) and math.isfinite(v) for v in (low, high)) or not self.physical_min <= low < high <= self.physical_max:
                raise ValueError("Neplatné teplotní limity senzoru.")
        if not isinstance(self.api_sensor_map, dict) or not set(self.api_sensor_map).issubset({"blue"}):
            raise ValueError("Zákaznické přiřazení smí obsahovat pouze vlastní senzor Blue.")
        uuids = []
        for quantities in self.api_sensor_map.values():
            if not isinstance(quantities, dict) or not set(quantities).issubset({"temperature", "humidity", "illumination"}):
                raise ValueError("Neplatné veličiny zákaznických senzorů.")
            for uuid in quantities.values():
                if not isinstance(uuid, str):
                    raise ValueError("Zákaznické UUID musí být řetězec.")
                if uuid:
                    uuids.append(uuid)
        if len(uuids) != len(set(uuids)):
            raise ValueError("Každý zdroj a veličina musí mít vlastní zákaznické UUID.")
        if not {"red", "green", "blue"}.issubset({s["team"] for s in self.sensors}):
            raise ValueError("Nastavte alespoň jeden senzor každého týmu red, green, blue.")
