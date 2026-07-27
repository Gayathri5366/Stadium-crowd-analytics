"""
In-memory stand-in for the DynamoDB single-table design used by the real
AWS backend: partition key = ZONE#<zone>, sort key distinguishes the
latest reading per sensor type (LATEST#<sensor_type>), a time-series
reading (READING#<sensor_type>#<timestamp>), or an alert (ALERT#<timestamp>).
"""
import threading
import time

MAX_ALERTS_KEPT = 1000
MAX_EVENTS_KEPT = 1000
MAX_READINGS_PER_KEY = 30


class InMemoryTable:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: dict[str, dict[str, dict]] = {}  # items[pk][sk] = item
        self._alerts: list[dict] = []        # newest-first
        self._recent_events: list[dict] = []  # newest-first

    @staticmethod
    def _pk(zone: str) -> str:
        return f"ZONE#{zone}"

    def put_reading(self, reading: dict):
        pk = self._pk(reading["zone"])
        sensor_type = reading["sensor_type"]
        ts = reading["timestamp"]
        sk_reading = f"READING#{sensor_type}#{ts}"
        sk_latest = f"LATEST#{sensor_type}"

        with self._lock:
            zone_items = self._items.setdefault(pk, {})
            zone_items[sk_reading] = {**reading, "pk": pk, "sk": sk_reading}
            zone_items[sk_latest] = {**reading, "pk": pk, "sk": sk_latest}

            reading_keys = [k for k in zone_items if k.startswith(f"READING#{sensor_type}#")]
            if len(reading_keys) > MAX_READINGS_PER_KEY:
                reading_keys.sort()  # ISO timestamps sort lexicographically
                for old_key in reading_keys[:-MAX_READINGS_PER_KEY]:
                    del zone_items[old_key]

            self._recent_events.insert(0, {**reading})
            del self._recent_events[MAX_EVENTS_KEPT:]

    def put_alert(self, reading: dict, alert_type: str, message: str, raised_at: float = None):
        raised_at = raised_at or time.time()
        pk = self._pk(reading["zone"])
        sk_alert = f"ALERT#{raised_at}"
        item = {
            **reading, "pk": pk, "sk": sk_alert,
            "alert_type": alert_type, "message": message, "raised_at": raised_at,
        }
        with self._lock:
            self._items.setdefault(pk, {})[sk_alert] = item
            self._alerts.insert(0, item)
            del self._alerts[MAX_ALERTS_KEPT:]
            self._recent_events.insert(0, {**reading, "alert_type": alert_type})
            del self._recent_events[MAX_EVENTS_KEPT:]

    def get_stadium_summaries(self) -> list[dict]:
        """One row per stadium, aggregating its LATEST# sensor readings -
        exactly what the dashboard's searchable table needs."""
        out = []
        with self._lock:
            for pk, zone_items in self._items.items():
                zone = pk.replace("ZONE#", "", 1)
                latest = {sk: item for sk, item in zone_items.items() if sk.startswith("LATEST#")}
                if not latest:
                    continue
                any_item = next(iter(latest.values()))
                summary = {
                    "zone": zone,
                    "stadium_name": any_item.get("stadium_name", zone),
                    "city": any_item.get("city", ""),
                    "capacity": any_item.get("capacity"),
                }
                for sk, item in latest.items():
                    sensor_type = sk.replace("LATEST#", "", 1)
                    summary[sensor_type] = item.get("value")
                    summary[f"{sensor_type}_at"] = item.get("timestamp")
                out.append(summary)
        return out

    def get_stadium_detail(self, zone: str) -> dict | None:
        pk = self._pk(zone)
        with self._lock:
            zone_items = self._items.get(pk)
            if not zone_items:
                return None
            latest = {sk.replace("LATEST#", "", 1): item for sk, item in zone_items.items() if sk.startswith("LATEST#")}
            alerts = sorted(
                (item for sk, item in zone_items.items() if sk.startswith("ALERT#")),
                key=lambda i: i["raised_at"], reverse=True,
            )
            any_item = next(iter(latest.values())) if latest else {}
            return {
                "zone": zone,
                "stadium_name": any_item.get("stadium_name", zone),
                "city": any_item.get("city", ""),
                "capacity": any_item.get("capacity"),
                "latest": latest,
                "alerts": alerts[:50],
            }

    def get_recent_events(self, limit: int = 50) -> list[dict]:
        with self._lock:
            return list(self._recent_events[:limit])

    def get_recent_alerts(self, limit: int = 50) -> list[dict]:
        with self._lock:
            return list(self._alerts[:limit])


table = InMemoryTable()