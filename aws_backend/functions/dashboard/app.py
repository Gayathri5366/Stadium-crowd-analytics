"""
DashboardFunction — serves the static dashboard page plus JSON endpoints
(config, stadium summaries for the table, per-stadium detail, recent
alerts), all read directly from DynamoDB, behind the same API Gateway
used for ingestion. Routed via a single Lambda proxy (API Gateway
{proxy+}).

Trade-off: the all-stadiums summary (/api/stadiums) uses a table Scan
with a filter expression, since it needs every partition's LATEST# items.
The per-stadium detail (/api/stadiums/<zone>) is a Query on a known pk,
which is efficient at any scale.
"""
import json
import os
from decimal import Decimal
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Key, Attr

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(os.environ["TABLE_NAME"])

STATIC_DIR = Path(__file__).resolve().parent / "static"

GATE_SURGE_DELTA = 20
OCCUPANCY_ALERT_PCT = 90.0
TEMP_ALERT_MAX_C = 30.0
HUMIDITY_ALERT_MAX_PCT = 90.0
NOISE_ALERT_MAX_DB = 100.0
WIFI_STRAIN_FRACTION = 0.6

MIME_TYPES = {".html": "text/html", ".css": "text/css", ".js": "application/javascript"}


def _decimal_default(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    raise TypeError


def _json_response(body_dict, status_code=200):
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body_dict, default=_decimal_default),
    }


def _static_response(relative_path: str):
    file_path = STATIC_DIR / relative_path
    if not file_path.exists() or not file_path.is_file():
        return {"statusCode": 404, "body": "Not found"}
    content_type = MIME_TYPES.get(file_path.suffix, "application/octet-stream")
    return {
        "statusCode": 200,
        "headers": {"Content-Type": content_type},
        "body": file_path.read_text(),
    }


def _get_stadium_summaries():
    resp = table.scan(FilterExpression=Attr("sk").begins_with("LATEST#"))
    by_zone = {}
    for item in resp.get("Items", []):
        zone = item["zone"]
        row = by_zone.setdefault(zone, {
            "zone": zone, "stadium_name": item.get("stadium_name", zone),
            "city": item.get("city", ""), "capacity": item.get("capacity"),
        })
        row[item["sensor_type"]] = item.get("value")
        row[f"{item['sensor_type']}_at"] = item.get("timestamp")
    return list(by_zone.values())


def _get_stadium_detail(zone):
    resp = table.query(KeyConditionExpression=Key("pk").eq(f"ZONE#{zone}"))
    items = resp.get("Items", [])
    if not items:
        return None

    latest = {}
    alerts = []
    meta = {}
    for item in items:
        sk = item["sk"]
        if sk.startswith("LATEST#"):
            latest[sk.replace("LATEST#", "", 1)] = item
            meta = item
        elif sk.startswith("ALERT#"):
            alerts.append(item)

    alerts.sort(key=lambda i: float(i["raised_at"]), reverse=True)
    return {
        "zone": zone,
        "stadium_name": meta.get("stadium_name", zone),
        "city": meta.get("city", ""),
        "capacity": meta.get("capacity"),
        "latest": latest,
        "alerts": alerts[:50],
    }


def _get_recent_alerts(limit=50):
    resp = table.scan(FilterExpression=Attr("sk").begins_with("ALERT#"))
    items = resp.get("Items", [])
    items.sort(key=lambda i: float(i.get("raised_at", 0)), reverse=True)
    return items[:limit]


def handler(event, context):
    path = (event.get("path") or "/").rstrip("/") or "/"
    query = event.get("queryStringParameters") or {}

    if path == "/config":
        return _json_response({
            "gate_surge_delta": GATE_SURGE_DELTA,
            "occupancy_alert_pct": OCCUPANCY_ALERT_PCT,
            "temp_alert_max_c": TEMP_ALERT_MAX_C,
            "humidity_alert_max_pct": HUMIDITY_ALERT_MAX_PCT,
            "noise_alert_max_db": NOISE_ALERT_MAX_DB,
            "wifi_strain_fraction": WIFI_STRAIN_FRACTION,
        })

    if path == "/api/stadiums":
        return _json_response({"stadiums": _get_stadium_summaries()})

    if path.startswith("/api/stadiums/"):
        zone = path.rsplit("/", 1)[-1]
        detail = _get_stadium_detail(zone)
        if detail is None:
            return _json_response({"error": "not found"}, 404)
        return _json_response(detail)

    if path == "/api/alerts":
        limit = int(query.get("limit", 50))
        return _json_response({"alerts": _get_recent_alerts(limit)})

    if path == "/":
        return _static_response("index.html")

    return _static_response(path.lstrip("/"))
