import json
import math
import re
from decimal import Decimal
from datetime import datetime, timezone


class InvalidMeasurement(ValueError):
    pass


def iso_time(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_measurement(raw, config, now):
    try:
        if len(raw) > 16384:
            raise InvalidMeasurement("Zpráva překračuje 16 kB.")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise InvalidMeasurement("Zpráva musí být JSON objekt.")
        sensor = data.get(config.field_sensor)
        if not isinstance(sensor, str) or sensor not in {s["id"] for s in config.sensors}:
            raise InvalidMeasurement("Chybějící nebo neznámý identifikátor senzoru.")
        value = data.get(config.field_value)
        if type(value) not in (int, float) or not math.isfinite(value):
            raise InvalidMeasurement("Teplota musí být konečné číslo, nikoli řetězec nebo boolean.")
        if not config.physical_min <= value <= config.physical_max:
            raise InvalidMeasurement("Teplota je mimo fyzikální rozsah senzoru.")
        stamp = data.get(config.field_timestamp)
        if Decimal(str(value)).as_tuple().exponent < -2:
            raise InvalidMeasurement("Teplota smí mít nejvýše dvě desetinná místa.")
        humidity = data.get("humidity")
        illumination = data.get("illumination")
        if "humidity" in data:
            if type(humidity) not in (int, float) or not math.isfinite(humidity) or not 0 <= humidity <= 100 or Decimal(str(humidity)).as_tuple().exponent < -1:
                raise InvalidMeasurement("Vlhkost musí být 0–100 % s nejvýše jedním desetinným místem.")
        if "illumination" in data:
            if type(illumination) is not int or not 0 <= illumination <= 2147483647:
                raise InvalidMeasurement("Osvětlení musí být nezáporné celé číslo do 2147483647.")
        if config.timestamp_format == "utc_naive":
            if not isinstance(stamp, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}", stamp):
                raise InvalidMeasurement("Čas musí být UTC ve formátu YYYY-MM-DDTHH:MM:SS.ffffff.")
            timestamp = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%f").replace(tzinfo=timezone.utc).timestamp()
        elif config.timestamp_format == "iso":
            if not isinstance(stamp, str):
                raise InvalidMeasurement("Čas musí být ISO 8601 s časovým pásmem.")
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise InvalidMeasurement("Časová známka nemá časové pásmo.")
            timestamp = parsed.timestamp()
        else:
            if type(stamp) not in (int, float) or not math.isfinite(stamp):
                raise InvalidMeasurement("Čas musí být číselná unixová známka.")
            timestamp = stamp / (1000 if config.timestamp_format == "unix_ms" else 1)
        if not math.isfinite(timestamp) or timestamp < 0 or timestamp > now + config.future_tolerance:
            raise InvalidMeasurement("Časová známka je mimo povolený rozsah nebo v budoucnosti.")
        return sensor, float(value), timestamp, humidity, illumination
    except InvalidMeasurement:
        raise
    except (ValueError, TypeError, OverflowError, UnicodeError, RecursionError) as exc:
        raise InvalidMeasurement("Neplatný JSON nebo časová známka.") from exc
