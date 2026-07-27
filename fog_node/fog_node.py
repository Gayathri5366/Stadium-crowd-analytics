"""
Fog node — a single process covering every stadium in stadiums.yaml.

Subscribes to `stadium/+/+` over MQTT (matching the simulator's topic
scheme exactly: stadium/<zone>/<sensor_type>). For every incoming reading
it:

1. Evaluates a fixed threshold for that sensor type to decide routine vs
   alert-worthy.
2. Alert-worthy readings are wrapped and forwarded to the backend
   immediately, bypassing the batch window.
3. Routine readings are accumulated across ALL stadiums and flushed to the
   backend as a single batch every BATCH_INTERVAL_SECONDS (default 10s).
4. If the backend is unreachable, both batches and alerts are appended to
   a local write-ahead file and retried on every subsequent batch cycle.

Usage:
    python fog_node.py --broker localhost --backend-url http://localhost:5000/ingest
"""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common.schema import (
    TOPIC_WILDCARD, BATCH_INTERVAL_SECONDS,
    GATE_SURGE_DELTA, OCCUPANCY_ALERT_PCT, TEMP_ALERT_MAX_C,
    HUMIDITY_ALERT_MAX_PCT, NOISE_ALERT_MAX_DB, WIFI_STRAIN_FRACTION,
    ALERT_TYPES,
)

import paho.mqtt.client as mqtt
import requests


def parse_args():
    p = argparse.ArgumentParser(description="Fog node covering all stadiums")
    p.add_argument("--broker", default="localhost")
    p.add_argument("--port", type=int, default=1883)
    p.add_argument("--backend-url", default="http://localhost:5000/ingest",
                    help="cloud_stub locally, or the deployed API Gateway /ingest URL")
    p.add_argument("--wal-file", default="wal_fog.jsonl")
    return p.parse_args()


class FogNode:
    def __init__(self, backend_url, wal_path):
        self.backend_url = backend_url
        self.wal_path = wal_path
        self._routine_buffer: list[dict] = []
        self._buffer_lock = threading.Lock()
        self._stop_event = threading.Event()

    # ---- Rule evaluation ----

    def evaluate(self, reading: dict):
        """Returns a list of (alert_type, message) tuples for this reading."""
        sensor_type = reading["sensor_type"]
        value = reading.get("value", {})
        zone = reading.get("zone")
        name = reading.get("stadium_name", zone)

        if sensor_type == "gate_counter":
            delta = value.get("delta", 0)
            if delta >= GATE_SURGE_DELTA:
                return [("GATE_SURGE", f"{name}: {delta} people through the gate in one tick "
                                       f"(>= {GATE_SURGE_DELTA}).")]

        elif sensor_type == "occupancy":
            pct = value.get("occupancy_pct")
            if pct is not None and pct > OCCUPANCY_ALERT_PCT:
                return [("OVER_CAPACITY", f"{name}: occupancy {pct}% exceeds {OCCUPANCY_ALERT_PCT}% threshold.")]

        elif sensor_type == "environment":
            temp = value.get("temperature_c")
            humidity = value.get("humidity_pct")
            alerts = []
            if temp is not None and temp >= TEMP_ALERT_MAX_C:
                alerts.append(("EXTREME_HEAT", f"{name}: temperature {temp}\u00b0C exceeds {TEMP_ALERT_MAX_C}\u00b0C threshold."))
            if humidity is not None and humidity >= HUMIDITY_ALERT_MAX_PCT:
                alerts.append(("HIGH_HUMIDITY", f"{name}: humidity {humidity}% exceeds {HUMIDITY_ALERT_MAX_PCT}% threshold."))
            return alerts

        elif sensor_type == "noise":
            db = value.get("noise_db")
            if db is not None and db >= NOISE_ALERT_MAX_DB:
                return [("NOISE_EXCEEDED", f"{name}: noise {db}dB exceeds {NOISE_ALERT_MAX_DB}dB threshold.")]

        elif sensor_type == "wifi_density":
            devices = value.get("device_count")
            capacity = reading.get("capacity")
            if devices is not None and capacity:
                if devices > capacity * WIFI_STRAIN_FRACTION:
                    return [("CONNECTIVITY_STRAIN",
                             f"{name}: {devices} Wi-Fi devices straining capacity "
                             f"({capacity} seats, {WIFI_STRAIN_FRACTION*100:.0f}% threshold).")]

        return []

    # ---- MQTT ----

    def on_message(self, client, userdata, msg):
        try:
            reading = json.loads(msg.payload.decode("utf-8"))
        except json.JSONDecodeError as exc:
            print(f"[fog] dropped malformed message on {msg.topic}: {exc}")
            return

        alerts = self.evaluate(reading)
        if alerts:
            for alert_type, message in alerts:
                envelope = {
                    "kind": "alert",
                    "alert_type": alert_type,
                    "message": message,
                    "reading": reading,
                    "raised_at": time.time(),
                }
                print(f"[fog] ALERT {alert_type}: {message}")
                self._send_or_wal(envelope)
        else:
            with self._buffer_lock:
                self._routine_buffer.append(reading)

    # ---- Dispatch with write-ahead-log resilience ----

    def _send_or_wal(self, envelope: dict):
        try:
            resp = requests.post(self.backend_url, json=envelope, timeout=5.0)
            resp.raise_for_status()
        except requests.RequestException as exc:
            print(f"[fog] backend unreachable ({exc}); appending to WAL")
            self._append_to_wal(envelope)

    def _append_to_wal(self, envelope: dict):
        with open(self.wal_path, "a") as f:
            f.write(json.dumps(envelope) + "\n")

    def _retry_wal(self):
        if not Path(self.wal_path).exists():
            return
        with open(self.wal_path, "r") as f:
            lines = [line for line in f.read().splitlines() if line.strip()]
        if not lines:
            return

        print(f"[fog] retrying {len(lines)} WAL-buffered envelope(s)...")
        still_failing = []
        for line in lines:
            envelope = json.loads(line)
            try:
                resp = requests.post(self.backend_url, json=envelope, timeout=5.0)
                resp.raise_for_status()
            except requests.RequestException:
                still_failing.append(line)

        with open(self.wal_path, "w") as f:
            for line in still_failing:
                f.write(line + "\n")

        sent = len(lines) - len(still_failing)
        if sent:
            print(f"[fog] WAL retry: {sent} sent, {len(still_failing)} still buffered.")

    # ---- Batch flush loop ----

    def flush_loop(self):
        while not self._stop_event.wait(BATCH_INTERVAL_SECONDS):
            self._retry_wal()
            with self._buffer_lock:
                if not self._routine_buffer:
                    continue
                batch = self._routine_buffer
                self._routine_buffer = []
            envelope = {"kind": "batch", "readings": batch, "flushed_at": time.time()}
            print(f"[fog] flushing batch of {len(batch)} routine readings")
            self._send_or_wal(envelope)

    def stop(self):
        self._stop_event.set()


def main():
    args = parse_args()
    node = FogNode(backend_url=args.backend_url, wal_path=args.wal_file)

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fog-node")
    client.on_message = node.on_message
    client.connect(args.broker, args.port, keepalive=60)
    client.subscribe(TOPIC_WILDCARD, qos=1)
    print(f"[fog] subscribed to '{TOPIC_WILDCARD}', backend={args.backend_url}, "
          f"batch interval={BATCH_INTERVAL_SECONDS}s, wal={args.wal_file}")

    flush_thread = threading.Thread(target=node.flush_loop, daemon=True)
    flush_thread.start()

    try:
        client.loop_forever()
    except KeyboardInterrupt:
        pass
    finally:
        node.stop()
        client.disconnect()


if __name__ == "__main__":
    main()
