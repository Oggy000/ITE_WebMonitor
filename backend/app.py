"""Flask obsluhuje statický web a několik GET endpointů pro JavaScript."""
import csv
import hmac
import io
import logging

from flask import Flask, Response, jsonify, request, send_from_directory, stream_with_context
from werkzeug.exceptions import HTTPException

from .config import ROOT


def create_app(store, runtime):
    app = Flask(__name__, static_folder=str(ROOT / "frontend"), static_url_path="/assets")
    app.config.update(MAX_CONTENT_LENGTH=16384, JSON_SORT_KEYS=False)

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if request.path.startswith("/api/") or request.path == "/health":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/api/dashboard")
    def dashboard():
        return jsonify({**store.dashboard(), "system": runtime.health()})

    def query():
        sensor = request.args.get("sensor") or None
        if sensor and sensor not in {s["id"] for s in store.config.sensors}:
            raise ValueError("Neznámý senzor.")
        hours = int(request.args.get("hours", 24))
        if hours not in (1, 6, 24, 168):
            raise ValueError("Povolené intervaly: 1, 6, 24, 168 hodin.")
        return sensor, hours

    @app.get("/api/history")
    def history():
        sensor, hours = query()
        return jsonify({"hours": hours, "points": store.history(hours, sensor)})

    @app.get("/api/measurements")
    def measurements():
        sensor, hours = query()
        limit = int(request.args.get("limit", 20))
        offset = int(request.args.get("offset", 0))
        if not 1 <= limit <= 100 or not 0 <= offset <= 10000000:
            raise ValueError("Neplatné stránkování.")
        return jsonify(store.recent(sensor, limit, offset, hours))

    @app.get("/api/export.csv")
    def download():
        sensor, hours = query()

        @stream_with_context
        def generate():
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            yield "\ufeff"
            writer.writerow(["team_name", "temperature_celsius", "timestamp_utc"])
            yield buffer.getvalue()
            for row in store.export_rows(hours, sensor):
                buffer.seek(0)
                buffer.truncate()
                # Prevent spreadsheet formula injection through configured identifiers.
                safe = tuple("'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v for v in row)
                writer.writerow(safe)
                yield buffer.getvalue()
        return Response(generate(), mimetype="text/csv", headers={"Content-Disposition": 'attachment; filename="observatory-measurements.csv"'})

    @app.post("/api/ingest")
    def ingest():
        token = store.config.ingest_token
        if not token:
            return jsonify(error="HTTP příjem je vypnutý. Nastavte INGEST_TOKEN nebo použijte MQTT."), 403
        if not hmac.compare_digest(request.headers.get("Authorization", ""), "Bearer " + token):
            return jsonify(error="Neplatná autorizace."), 401
        result = store.ingest(request.get_data())
        status_code = {"rejected": 422, "accepted": 201, "duplicate": 200}
        return jsonify(result), status_code[result["status"]]

    @app.get("/health")
    def health():
        with store.connect() as db:
            db.execute("SELECT 1")
        return jsonify(status="ok")

    @app.get("/api/health")
    def diagnostics():
        with store.connect() as db:
            db.execute("SELECT 1").fetchone()
        return jsonify(status="ok", demo=store.config.demo, **runtime.health())

    @app.errorhandler(ValueError)
    def bad_request(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.name), error.code

    @app.errorhandler(Exception)
    def unexpected(error):
        logging.exception("Request failed")
        return jsonify(error="Interní chyba serveru. Podrobnosti jsou v serverovém logu."), 500

    return app
