"""
Shared thresholds and MQTT topic scheme. Single source of truth used by
the fog node, the local cloud_stub, and the real AWS backend.

Topic scheme (matches the sensor simulator exactly): stadium/<zone>/<sensor_type>
"""

TOPIC_WILDCARD = "stadium/+/+"

BATCH_INTERVAL_SECONDS = 10.0

# --- Rule thresholds, one per sensor type ---
GATE_SURGE_DELTA = 20            # people arriving in a single 2s tick
OCCUPANCY_ALERT_PCT = 90.0       # % of capacity
TEMP_ALERT_MAX_C = 30.0
HUMIDITY_ALERT_MAX_PCT = 90.0
NOISE_ALERT_MAX_DB = 100.0
WIFI_STRAIN_FRACTION = 0.6       # device_count > capacity * this fraction

ALERT_TYPES = {
    "GATE_SURGE": "An unusually large number of people arrived at the gate in one tick.",
    "OVER_CAPACITY": "Zone occupancy exceeded its configured threshold.",
    "EXTREME_HEAT": "Ambient temperature exceeded its configured threshold.",
    "HIGH_HUMIDITY": "Ambient humidity exceeded its configured threshold.",
    "NOISE_EXCEEDED": "Noise level exceeded its configured threshold.",
    "CONNECTIVITY_STRAIN": "Wi-Fi device count is straining capacity for this venue.",
}
