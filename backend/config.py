"""Nastavení z .env a dvou JSON souborů. Hesla zůstávají jen na serveru."""
import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path=ROOT / ".env"):
    """Načte .env; hodnoty nastavené v terminálu mají přednost."""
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
    api_sensors_url: str = ""
    api_alerts_url: str = ""
    api_sensor_map_file: str = "config/aimtec_sensors.json"
    api_sensor_map: dict = field(default_factory=dict)
    api_min_interval: float = 0.25
    api_username: str = ""
    api_password: str = ""
    api_auth_url: str = ""
    ingest_token: str = ""
    sensors: list = field(default_factory=lambda: [
        {"id": "blue", "name": "Senzor Blue", "team": "blue", "location": "Náš tým"},
        {"id": "red", "name": "Senzor Red", "team": "red", "location": "Tým Red", "temperature_min": 18, "temperature_max": 27},
        {"id": "green", "name": "Senzor Green", "team": "green", "location": "Tým Green", "temperature_min": 19, "temperature_max": 25.5},
        {"id": "white", "name": "Senzor White", "team": "white", "location": "Tým White"},
    ])

    @classmethod
    def from_env(cls, demo=False):
        # Každé nastavení je uvedené přímo, bez automatického přetypování atributů.
        config = cls(
            demo=demo or boolean("DEMO_MODE"),
            database=os.getenv("DATABASE", "data/observatory.sqlite3"),
            host=os.getenv("HOST", "127.0.0.1"),
            port=int(os.getenv("PORT", "8000")),
            offline_seconds=int(os.getenv("OFFLINE_SECONDS", "130")),
            temperature_min=float(os.getenv("TEMPERATURE_MIN", "17.5")),
            temperature_max=float(os.getenv("TEMPERATURE_MAX", "26.5")),
            physical_min=float(os.getenv("PHYSICAL_MIN", "-55")),
            physical_max=float(os.getenv("PHYSICAL_MAX", "125")),
            refresh_seconds=int(os.getenv("REFRESH_SECONDS", "5")),
            mqtt_host=os.getenv("MQTT_HOST", ""),
            mqtt_port=int(os.getenv("MQTT_PORT", "1883")),
            mqtt_topics=os.getenv("MQTT_TOPICS", cls.mqtt_topics),
            mqtt_username=os.getenv("MQTT_USERNAME", ""),
            mqtt_password=os.getenv("MQTT_PASSWORD", ""),
            mqtt_tls=boolean("MQTT_TLS"),
            mqtt_ca=os.getenv("MQTT_CA", ""),
            mqtt_client_id=os.getenv("MQTT_CLIENT_ID", ""),
            api_url=os.getenv("API_URL", ""),
            api_sensors_url=os.getenv("API_SENSORS_URL", ""),
            api_alerts_url=os.getenv("API_ALERTS_URL", ""),
            api_auth_url=os.getenv("API_AUTH_URL", ""),
            api_username=os.getenv("API_USERNAME", ""),
            api_password=os.getenv("API_PASSWORD", ""),
            api_sensor_map_file=os.getenv("API_SENSOR_MAP_FILE", "config/aimtec_sensors.json"),
            api_min_interval=float(os.getenv("API_MIN_INTERVAL", "0.25")),
            ingest_token=os.getenv("INGEST_TOKEN", ""),
        )
        if config.demo:
            config.database = os.getenv("DEMO_DATABASE", "data/demo.sqlite3")
            if Path(config.database).resolve() == Path(os.getenv("DATABASE", cls.database)).resolve():
                raise ValueError("Demo musí používat jinou databázi než skutečná měření.")
        sensor_file = os.getenv("SENSORS_FILE", str(ROOT / "config/sensors.json"))
        if Path(sensor_file).exists():
            config.sensors = json.loads(Path(sensor_file).read_text())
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
        if not math.isfinite(self.api_min_interval) or not 0 <= self.api_min_interval <= 10:
            raise ValueError("API_MIN_INTERVAL musí být 0–10 sekund.")
        if self.api_url and not self.demo:
            if not all((self.api_sensors_url, self.api_auth_url, self.api_username, self.api_password)):
                raise ValueError("Aimtec export vyžaduje API_SENSORS_URL, API_AUTH_URL, API_USERNAME a API_PASSWORD.")
        if not self.physical_min <= self.temperature_min < self.temperature_max <= self.physical_max:
            raise ValueError("Neplatné teplotní limity.")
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
