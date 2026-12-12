"""Jediný vstupní formát: školní MQTT zpráva s časem v UTC."""
import json
import math
import re
from decimal import Decimal
from datetime import datetime, timezone


class InvalidMeasurement(ValueError):
    pass


def iso_time(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_measurement(raw, config, now, topic=None):
    """Zkontroluje školní formát. Neplatná zpráva se nikdy nedostane do měření."""
    try:
        if len(raw) > 16384:
            raise InvalidMeasurement("Zpráva překračuje 16 kB.")
        # json.loads sám přijímá i UTF-16, broker ale vyžaduje UTF-8.
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise InvalidMeasurement("Zpráva musí být JSON objekt.")
        sensor = data.get("team_name")
        if not isinstance(sensor, str) or sensor not in {s["id"] for s in config.sensors}:
            raise InvalidMeasurement("Chybějící nebo neznámý identifikátor senzoru.")
        if topic is not None and topic != "ite26/" + sensor:
            raise InvalidMeasurement("Tým ve zprávě neodpovídá MQTT tématu.")
        value = data.get("temperature")
        if type(value) not in (int, float) or not math.isfinite(value):
            raise InvalidMeasurement("Teplota musí být konečné číslo, nikoli řetězec nebo boolean.")
        stamp = data.get("timestamp")
        if Decimal(str(value)).as_tuple().exponent < -2:
            raise InvalidMeasurement("Teplota smí mít nejvýše dvě desetinná místa.")
        humidity = data.get("humidity")
        illumination = data.get("illumination")
        if "humidity" in data:
            if (type(humidity) not in (int, float) or not math.isfinite(humidity)
                    or not 0 <= humidity <= 100
                    or Decimal(str(humidity)).as_tuple().exponent < -1):
                raise InvalidMeasurement("Vlhkost musí být 0–100 % s nejvýše jedním desetinným místem.")
        if "illumination" in data:
            if type(illumination) is not int or illumination < 0:
                raise InvalidMeasurement("Osvětlení musí být nezáporné celé číslo.")
        timestamp_pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}"
        if not isinstance(stamp, str) or not re.fullmatch(timestamp_pattern, stamp):
            raise InvalidMeasurement("Čas musí být UTC ve formátu YYYY-MM-DDTHH:MM:SS.ffffff.")
        timestamp = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=timezone.utc).timestamp()
        warnings = []
        if not config.physical_min <= value <= config.physical_max:
            warnings.append("Teplota je mimo měřicí rozsah DS18B20.")
        if abs(timestamp - now) > 120:
            warnings.append("Čas měření se liší od času přijetí o více než dvě minuty.")
        if data.keys() - {"team_name", "temperature", "timestamp", "humidity", "illumination"}:
            warnings.append("Zpráva obsahuje neznámé položky.")
        return sensor, float(value), timestamp, humidity, illumination, warnings
    except InvalidMeasurement:
        raise
    except (ValueError, TypeError, OverflowError, UnicodeError, RecursionError) as exc:
        raise InvalidMeasurement("Neplatný JSON nebo časová známka.") from exc
