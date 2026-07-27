"""
Local stand-in for the AWS ingestion + dashboard endpoints ("cloud_stub").
Mirrors the exact JSON payload contract of the real AWS backend so the
sensor and fog layers can be developed and demonstrated entirely locally.

Run:
    python app.py
Then point the fog node at:
    --backend-url http://localhost:5000/ingest
And open the dashboard at:
    http://localhost:5000/
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common.schema import (
    GATE_SURGE_DELTA, OCCUPANCY_ALERT_PCT, TEMP_ALERT_MAX_C,
    HUMIDITY_ALERT_MAX_PCT, NOISE_ALERT_MAX_DB, WIFI_STRAIN_FRACTION,
)
from store import table

from flask import Flask, request, jsonify, send_from_directory

STATIC_DIR = Path(__file__).resolve().parent.parent / "dashboard_static"

app = Flask(__name__, static_folder=None)


@app.route("/ingest", methods=["POST"])
def ingest():
    envelope = request.get_json(force=True, silent=True)
    if not envelope or "kind" not in envelope:
        return jsonify({"error": "invalid envelope"}), 400

    if envelope["kind"] == "batch":
        for reading in envelope.get("readings", []):
            table.put_reading(reading)
        return jsonify({"accepted": len(envelope.get("readings", []))}), 202

    elif envelope["kind"] == "alert":
        reading = envelope["reading"]
        table.put_reading(reading)
        table.put_alert(
            reading, envelope["alert_type"], envelope.get("message", ""),
            raised_at=envelope.get("raised_at"),
        )
        return jsonify({"accepted": 1}), 202

    return jsonify({"error": f"unknown kind {envelope['kind']!r}"}), 400


@app.route("/config")
def config():
    return jsonify({
        "gate_surge_delta": GATE_SURGE_DELTA,
        "occupancy_alert_pct": OCCUPANCY_ALERT_PCT,
        "temp_alert_max_c": TEMP_ALERT_MAX_C,
        "humidity_alert_max_pct": HUMIDITY_ALERT_MAX_PCT,
        "noise_alert_max_db": NOISE_ALERT_MAX_DB,
        "wifi_strain_fraction": WIFI_STRAIN_FRACTION,
        "server_time": time.time(),
    })


@app.route("/api/stadiums")
def api_stadiums():
    """One row per stadium - powers the dashboard's searchable table."""
    return jsonify({"stadiums": table.get_stadium_summaries()})


@app.route("/api/stadiums/<zone>")
def api_stadium_detail(zone):
    detail = table.get_stadium_detail(zone)
    if detail is None:
        return jsonify({"error": "not found"}), 404
    return jsonify(detail)


@app.route("/api/events")
def api_events():
    limit = int(request.args.get("limit", 50))
    return jsonify({"events": table.get_recent_events(limit)})


@app.route("/api/alerts")
def api_alerts():
    limit = int(request.args.get("limit", 50))
    return jsonify({"alerts": table.get_recent_alerts(limit)})


# ---- Static dashboard, served relative to this app's own root ----

@app.route("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.route("/<path:filename>")
def static_files(filename):
    return send_from_directory(STATIC_DIR, filename)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)