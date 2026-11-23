"""Requeue retained Blue readings once when switching to canonical customer UUIDs.

Run while the collector is stopped. No customer records or SQLite measurements
are deleted. deploy/start-vm.sh performs this before starting the updated app.
"""
import argparse
import hashlib
import json

from .config import Config, load_env
from .store import Store


def requeue_blue(store, apply=False):
    c = store.config
    if c.api_format != 'aimtec':
        return 0
    target = c.api_sensor_map.get('blue', {})
    if not target.get('temperature'):
        raise ValueError('Chybí cílový teplotní senzor Blue; migrace se neprovede.')
    revision = hashlib.sha256(json.dumps({'scope':'blue-only-v1', 'targets':target}, sort_keys=True).encode()).hexdigest()
    with store.connect() as db:
        previous = db.execute("SELECT value FROM metadata WHERE name='canonical_blue_mapping'").fetchone()
        if previous and previous['value'] == revision:
            return 0
        count = db.execute("SELECT COUNT(*) FROM measurements m WHERE sensor_id='blue' AND NOT EXISTS (SELECT 1 FROM outbox o WHERE o.measurement_id=m.id)").fetchone()[0]
        if apply:
            db.execute("INSERT OR IGNORE INTO outbox(measurement_id) SELECT id FROM measurements WHERE sensor_id='blue'")
            # Every Blue message is queued; old totals included other teams.
            # Restart the completed-message count for the corrected Blue scope.
            db.execute("UPDATE counters SET value=0 WHERE name='exported'")
            db.execute("INSERT INTO metadata VALUES ('canonical_blue_mapping',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (revision,))
            if count:
                store.event('export', f'Oprava přiřazení Blue: {count} uložených měření vráceno do fronty pro původní zákaznické senzory.', db=db)
        return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Vrátit měření Blue do fronty; jinak pouze plán')
    args = parser.parse_args()
    load_env()
    config = Config.from_env()
    if config.demo:
        print('Demo: žádná zákaznická migrace.')
        return
    count = requeue_blue(Store(config), apply=args.apply)
    print(json.dumps({'blue_readings_requeued' if args.apply else 'blue_readings_to_requeue':count,
                      'measurements_deleted':0, 'customer_records_deleted':0}, ensure_ascii=False))


if __name__ == '__main__': main()
