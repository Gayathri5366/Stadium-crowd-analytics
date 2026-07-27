"""
ProcessFunction — triggered by SQS in batches of up to 10 messages. AWS
scales concurrent invocations of this function automatically with queue
depth.

Writes to the single-table design:
  pk = ZONE#<zone>
  sk = READING#<sensor_type>#<timestamp> | LATEST#<sensor_type> | ALERT#<timestamp>
"""
import json
import os
from decimal import Decimal

import boto3

dynamodb = boto3.resource("dynamodb")
table = dynamodb.Table(os.environ["TABLE_NAME"])


def _pk(zone: str) -> str:
    return f"ZONE#{zone}"


def _decimalize(obj):
    """Recursively converts floats to Decimal (DynamoDB requirement);
    readings here have a nested `value` dict, so this must recurse."""
    if isinstance(obj, float):
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: _decimalize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_decimalize(v) for v in obj]
    return obj


def _put_reading(reading: dict):
    pk = _pk(reading["zone"])
    sensor_type = reading["sensor_type"]
    ts = reading["timestamp"]
    sk_reading = f"READING#{sensor_type}#{ts}"
    sk_latest = f"LATEST#{sensor_type}"
    item = _decimalize(reading)

    with table.batch_writer() as batch:
        batch.put_item(Item={**item, "pk": pk, "sk": sk_reading})
        batch.put_item(Item={**item, "pk": pk, "sk": sk_latest})


def _put_alert(reading: dict, alert_type: str, message: str, raised_at: float):
    pk = _pk(reading["zone"])
    sk_alert = f"ALERT#{raised_at}"
    item = {
        **_decimalize(reading), "pk": pk, "sk": sk_alert,
        "alert_type": alert_type, "message": message,
        "raised_at": Decimal(str(raised_at)),
    }
    table.put_item(Item=item)


def handler(event, context):
    for record in event.get("Records", []):
        envelope = json.loads(record["body"])

        if envelope["kind"] == "batch":
            for reading in envelope.get("readings", []):
                _put_reading(reading)

        elif envelope["kind"] == "alert":
            reading = envelope["reading"]
            _put_reading(reading)
            _put_alert(
                reading, envelope["alert_type"], envelope.get("message", ""),
                raised_at=envelope.get("raised_at"),
            )

    return {"statusCode": 200}
