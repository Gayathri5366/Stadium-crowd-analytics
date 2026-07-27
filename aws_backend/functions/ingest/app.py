"""
IngestFunction — thin, fast path behind API Gateway's POST /ingest.
Validates the envelope shape and pushes it onto SQS, then returns
immediately, so the request-handling path can absorb bursts from many
stadiums publishing concurrently.
"""
import json
import os
import boto3

sqs = boto3.client("sqs")
QUEUE_URL = os.environ["QUEUE_URL"]


def handler(event, context):
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _response(400, {"error": "invalid JSON body"})

    if "kind" not in body or body["kind"] not in ("batch", "alert"):
        return _response(400, {"error": "envelope must have kind: 'batch' or 'alert'"})

    sqs.send_message(QueueUrl=QUEUE_URL, MessageBody=json.dumps(body))
    return _response(202, {"accepted": True})


def _response(status_code, body_dict):
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body_dict),
    }
