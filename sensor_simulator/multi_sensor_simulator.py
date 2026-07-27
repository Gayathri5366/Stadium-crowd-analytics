"""
Multi-zone sensor simulator (Sensor layer) -- ALL STADIUMS EDITION
--------------------------------------------------------------------
Runs sensors for every stadium listed in stadiums.yaml (real Irish
GAA/football/rugby grounds) in a SINGLE process, instead of needing one
terminal per stadium.

Design note: rather than one thread per (stadium, sensor_type) pair, each
stadium gets ONE thread. That thread internally tracks a "next due" time
per sensor type and fires each sensor independently, so publish
frequencies stay exactly as configured (gate_counter every 2s, occupancy
every 3s, etc.) without needing hundreds of OS threads.

Run (from the sensor_simulator/ directory):
    python multi_sensor_simulator.py
    python multi_sensor_simulator.py ../stadiums.yaml --broker localhost
"""
import argparse
import json
import random
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt
import requests
import yaml

DEFAULT_STADIUMS_PATH = Path(__file__).resolve().parent.parent / "stadiums.yaml"

# Same 5 sensor types / intervals / units used throughout the project.
SENSOR_DEFS = [
    {"type": "gate_counter", "interval_seconds": 2, "unit": "people"},
    {"type": "occupancy", "interval_seconds": 3, "unit": "percent"},
    {"type": "environment", "interval_seconds": 30, "unit": "celsius/percent_humidity"},
    {"type": "noise", "interval_seconds": 5, "unit": "dB"},
    {"type": "wifi_density", "interval_seconds": 8, "unit": "devices"},
]


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def gen_gate_counter(state):
    delta = random.randint(-5, 25)
    state["count"] = max(0, state.get("count", 0) + delta)
    return {"delta": delta, "cumulative_count": state["count"]}


def gen_occupancy(state):
    prev = state.get("occupancy_pct", 20.0)
    drift = random.uniform(-3, 5)
    val = min(100.0, max(0.0, prev + drift))
    state["occupancy_pct"] = val
    return {"occupancy_pct": round(val, 1)}


def gen_environment(state):
    # Real live weather for this stadium's real-world location, via the
    # free Open-Meteo API (no key required). Cached per-stadium for 5
    # minutes so many stadiums don't hammer the API on every tick. Falls
    # back to a plausible synthetic reading if the API is unreachable.
    lat, lon = state.get("latitude"), state.get("longitude")
    now = time.time()
    cache_age = now - state.get("_weather_fetched_at", 0)

    if lat is not None and lon is not None and cache_age > 300:
        try:
            resp = requests.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m",
                },
                timeout=5,
            )
            resp.raise_for_status()
            current = resp.json()["current"]
            state["_weather_cache"] = {
                "temperature_c": round(current["temperature_2m"], 1),
                "humidity_pct": round(current["relative_humidity_2m"], 1),
            }
            state["_weather_fetched_at"] = now
        except (requests.RequestException, KeyError, ValueError):
            pass  # keep serving whatever we last had, or fall back below

    if "_weather_cache" in state:
        return state["_weather_cache"]

    return {
        "temperature_c": round(random.uniform(16, 26), 1),
        "humidity_pct": round(random.uniform(30, 70), 1),
    }


def gen_noise(state):
    base = 65 + (state.get("occupancy_pct", 20) / 100) * 40
    return {"noise_db": round(base + random.uniform(-5, 8), 1)}


def gen_wifi_density(state):
    approx_people = state.get("count", 200)
    return {"device_count": int(approx_people * random.uniform(0.5, 0.9))}


GENERATORS = {
    "gate_counter": gen_gate_counter,
    "occupancy": gen_occupancy,
    "environment": gen_environment,
    "noise": gen_noise,
    "wifi_density": gen_wifi_density,
}


def stadium_loop(client, stadium, stop_event):
    zone = stadium["zone"]
    shared_state = {
        "latitude": stadium.get("latitude"),
        "longitude": stadium.get("longitude"),
    }
    stadium_meta = {
        "stadium_name": stadium.get("stadium_name"),
        "city": stadium.get("city"),
        "capacity": stadium.get("capacity"),
    }

    # Spread first publishes out over a couple of seconds so many stadiums
    # don't all fire in the same instant.
    next_due = {d["type"]: time.time() + random.uniform(0, 2) for d in SENSOR_DEFS}

    while not stop_event.is_set():
        now = time.time()
        for d in SENSOR_DEFS:
            stype = d["type"]
            if now >= next_due[stype]:
                gen_fn = GENERATORS[stype]
                payload = {
                    "zone": zone,
                    "sensor_type": stype,
                    "unit": d["unit"],
                    "timestamp": now_iso(),
                    "value": gen_fn(shared_state),
                    **stadium_meta,
                }
                topic = f"stadium/{zone}/{stype}"
                client.publish(topic, json.dumps(payload), qos=1)
                next_due[stype] = now + d["interval_seconds"]
        stop_event.wait(0.5)


def main():
    parser = argparse.ArgumentParser(description="Multi-stadium sensor simulator")
    parser.add_argument("stadiums_path", nargs="?", default=str(DEFAULT_STADIUMS_PATH))
    parser.add_argument("--broker", default="localhost")
    parser.add_argument("--port", type=int, default=1883)
    args = parser.parse_args()

    with open(args.stadiums_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    stadiums = cfg["stadiums"]

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.connect(args.broker, args.port, keepalive=60)
    client.loop_start()

    print(f"[sensors] starting {len(stadiums)} stadiums in one process "
          f"(broker {args.broker}:{args.port})...")

    stop_event = threading.Event()
    threads = []
    for stadium in stadiums:
        t = threading.Thread(target=stadium_loop, args=(client, stadium, stop_event), daemon=True)
        t.start()
        threads.append(t)

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Stopping sensors...")
        stop_event.set()
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
