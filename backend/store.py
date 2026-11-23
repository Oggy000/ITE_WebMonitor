import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .validation import InvalidMeasurement, iso_time, parse_measurement


class Store:
    def __init__(self, config):
        self.config = config
        Path(config.database).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS measurements (
                    id INTEGER PRIMARY KEY, sensor_id TEXT NOT NULL,
                    temperature REAL NOT NULL, measured_at REAL NOT NULL,
                    received_at REAL NOT NULL,
                    humidity REAL, illumination INTEGER,
                    UNIQUE(sensor_id, measured_at, temperature)
                );
                CREATE INDEX IF NOT EXISTS measurements_sensor_time
                    ON measurements(sensor_id, measured_at DESC);
                CREATE INDEX IF NOT EXISTS measurements_time ON measurements(measured_at);
                CREATE TABLE IF NOT EXISTS outbox (
                    measurement_id INTEGER PRIMARY KEY REFERENCES measurements(id),
                    attempts INTEGER NOT NULL DEFAULT 0, next_attempt REAL NOT NULL DEFAULT 0,
                    last_error TEXT
                );
                CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, timestamp REAL NOT NULL, level TEXT NOT NULL,
                    category TEXT NOT NULL, message TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS metadata (name TEXT PRIMARY KEY, value TEXT);
            """)
            # Older versions queued all teams. Only remove export jobs; keep
            # every source measurement for visualization and statistics.
            removed = db.execute("DELETE FROM outbox WHERE measurement_id IN (SELECT id FROM measurements WHERE sensor_id<>'blue')").rowcount
            if removed:
                self.event("export", f"Z exportní fronty vyřazeno {removed} zpráv ostatních týmů. Jejich historie zůstává uložená.", db=db)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.config.database, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def increment(db, name):
        db.execute("INSERT INTO counters VALUES (?,1) ON CONFLICT(name) DO UPDATE SET value=value+1", (name,))

    def event(self, category, message, level="info", db=None):
        if db is None:
            with self.connect() as conn:
                self.event(category, message, level, conn)
            return
        db.execute("INSERT INTO events(timestamp,level,category,message) VALUES (?,?,?,?)",
                   (time.time(), level, category, message[:500]))
        db.execute("DELETE FROM events WHERE id <= (SELECT COALESCE(MAX(id),0)-500 FROM events)")

    def ingest(self, raw, now=None, enqueue=True):
        now = time.time() if now is None else now
        try:
            sensor, value, stamp, humidity, illumination = parse_measurement(raw, self.config, now)
        except InvalidMeasurement as exc:
            with self.connect() as db:
                self.increment(db, "invalid")
                self.event("validation", str(exc), "error", db)
            return {"status": "rejected", "error": str(exc)}
        with self.connect() as db:
            cursor = db.execute("INSERT OR IGNORE INTO measurements(sensor_id,temperature,measured_at,received_at,humidity,illumination) VALUES (?,?,?,?,?,?)",
                                (sensor, value, stamp, now, humidity, illumination))
            if not cursor.rowcount:
                self.increment(db, "duplicates")
                return {"status": "duplicate"}
            self.increment(db, "valid")
            if enqueue and not self.config.demo and sensor == "blue":
                db.execute("INSERT INTO outbox(measurement_id) VALUES (?)", (cursor.lastrowid,))
        return {"status": "accepted", "id": cursor.lastrowid}

    def dashboard(self, now=None):
        now = time.time() if now is None else now
        sensors = []
        with self.connect() as db:
            for sensor in self.config.sensors:
                latest = db.execute("SELECT * FROM measurements WHERE sensor_id=? AND measured_at<=? ORDER BY measured_at DESC,id DESC LIMIT 1",
                                    (sensor["id"], now)).fetchone()
                stats = dict(db.execute("SELECT AVG(temperature) average,COUNT(*) count,MIN(temperature) minimum,MAX(temperature) maximum FROM measurements WHERE sensor_id=? AND measured_at BETWEEN ? AND ?",
                                        (sensor["id"], now - 86400, now)).fetchone())
                total = db.execute("SELECT COUNT(*) FROM measurements WHERE sensor_id=?", (sensor["id"],)).fetchone()[0]
                value = latest["temperature"] if latest else None
                age = max(0, now - latest["measured_at"]) if latest else None
                low, high = self.config.temperature_limits(sensor["id"])
                alert = None if value is None else ("low" if value < low else "high" if value > high else None)
                sensors.append({**sensor, "temperature": value,
                                "humidity": latest["humidity"] if latest else None,
                                "illumination": latest["illumination"] if latest else None,
                                "last_measured_at": iso_time(latest["measured_at"]) if latest else None,
                                "last_received_at": iso_time(latest["received_at"]) if latest else None,
                                "age_seconds": age, "status": "waiting" if latest is None else "offline" if age > self.config.offline_seconds else "online",
                                "alert": alert, "limits": {"min": low, "max": high},
                                "stats_24h": stats, "total_count": total})
            counters = {r["name"]: r["value"] for r in db.execute("SELECT * FROM counters")}
            pending = db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
            last_export = db.execute("SELECT value FROM metadata WHERE name='last_export'").fetchone()
            events = [dict(r) for r in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 30")]
        return {"server_time": iso_time(now), "demo": self.config.demo, "sensors": sensors,
                "counters": {k: counters.get(k, 0) for k in ("valid", "invalid", "duplicates", "exported", "export_errors")},
                "export": {"configured": bool(self.config.api_url) and not self.config.demo, "pending": pending,
                           "source": "blue",
                           "last_success": last_export["value"] if last_export else None,
                           "sensor_mapping": self.config.api_sensor_map if self.config.api_format == "aimtec" else {}},
                "limits": {"min": self.config.temperature_min, "max": self.config.temperature_max,
                           "offline_seconds": self.config.offline_seconds, "refresh_seconds": self.config.refresh_seconds},
                "events": [{**e, "timestamp": iso_time(e["timestamp"])} for e in events]}

    def history(self, hours=24, sensor=None, now=None):
        now = time.time() if now is None else now
        # SQL aggregation caps chart payloads at ~360 points per sensor.
        bucket = max(10, int(hours * 3600 / 360))
        with self.connect() as db:
            rows = db.execute("""SELECT sensor_id,CAST(measured_at / ? AS INTEGER)*? timestamp,
                AVG(temperature) temperature,COUNT(*) count,MIN(temperature) minimum,MAX(temperature) maximum
                FROM measurements WHERE measured_at BETWEEN ? AND ? AND (? IS NULL OR sensor_id=?)
                GROUP BY sensor_id,CAST(measured_at / ? AS INTEGER) ORDER BY timestamp""",
                (bucket, bucket, now - hours * 3600, now, sensor, sensor, bucket)).fetchall()
        return [{**dict(r), "timestamp": iso_time(r["timestamp"])} for r in rows]

    def recent(self, sensor=None, limit=20, offset=0, hours=24):
        now = time.time()
        with self.connect() as db:
            params = (now - hours * 3600, now, sensor, sensor)
            where = " WHERE measured_at BETWEEN ? AND ? AND (? IS NULL OR sensor_id=?)"
            total = db.execute("SELECT COUNT(*) FROM measurements" + where, params).fetchone()[0]
            rows = db.execute("SELECT * FROM measurements" + where + " ORDER BY measured_at DESC,id DESC LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
        return {"total": total, "rows": [{**dict(r), "measured_at": iso_time(r["measured_at"]), "received_at": iso_time(r["received_at"])} for r in rows]}

    def export_rows(self, hours, sensor=None):
        now = time.time()
        with self.connect() as db:
            # Stream rather than truncating larger CSV downloads.
            for row in db.execute("SELECT sensor_id,temperature,measured_at FROM measurements WHERE measured_at BETWEEN ? AND ? AND (? IS NULL OR sensor_id=?) ORDER BY measured_at DESC", (now - hours * 3600, now, sensor, sensor)):
                yield row["sensor_id"], row["temperature"], iso_time(row["measured_at"])
