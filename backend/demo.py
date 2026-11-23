"""Explicit, isolated demo: no MQTT traffic and no customer API exports."""
import json
import math
import random
import time
from datetime import datetime, timezone

from .validation import parse_measurement


def message(config, sensor, value, stamp):
    if config.timestamp_format == "utc_naive":
        stamp = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")
    elif config.timestamp_format == "iso":
        stamp = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    elif config.timestamp_format == "unix_ms":
        stamp *= 1000
    return json.dumps({config.field_sensor: sensor, config.field_value: round(value, 2), config.field_timestamp: stamp})


def temperature(index, stamp):
    return [23.8, 25.6, 21.4, 22.5][index % 4] + 1.8 * math.sin(stamp / 5700 + index * 1.5) + 0.4 * math.sin(stamp / 600)


def seed(store):
    now = time.time()
    rng = random.Random(26)
    with store.connect() as db:
        exists = db.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
        if exists:
            return
        # One atomic transaction: fast on container volumes and safe if interrupted.
        rows = []
        for index, sensor in enumerate(store.config.sensors):
            for offset in range(86400, 0, -300):
                stamp = now - offset
                value = temperature(index, stamp) + rng.uniform(-0.15, 0.15)
                s, v, t, h, i = parse_measurement(message(store.config, sensor["id"], value, stamp), store.config, now)
                rows.append((s, v, t, now, h, i))
        db.executemany("INSERT INTO measurements(sensor_id,temperature,measured_at,received_at,humidity,illumination) VALUES (?,?,?,?,?,?)", rows)
        db.execute("INSERT INTO counters VALUES ('valid',?) ON CONFLICT(name) DO UPDATE SET value=value+excluded.value", (len(rows),))
        store.event("demo", "Demo režim: simulovaná data, izolovaná databáze. MQTT a zákaznický export jsou vypnuté.", db=db)


def simulate(store, stop):
    while not stop.is_set():
        now = time.time()
        for index, sensor in enumerate(store.config.sensors):
            store.ingest(message(store.config, sensor["id"], temperature(index, now), now), enqueue=False)
        stop.wait(10)
