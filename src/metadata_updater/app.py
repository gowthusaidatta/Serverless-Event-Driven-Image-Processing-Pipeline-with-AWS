import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_message(body: str) -> Dict[str, Any]:
    payload = json.loads(body)

    required_fields = ["originalKey", "processedKey", "timestamp", "status", "processingDetails"]
    missing = [field for field in required_fields if field not in payload]
    if missing:
        raise ValueError(f"Missing required fields: {', '.join(missing)}")

    return payload


def _table():
    table_name = os.environ["DYNAMODB_TABLE_NAME"]
    dynamodb = boto3.resource("dynamodb")
    return dynamodb.Table(table_name)


def persist_metadata(payload: Dict[str, Any]) -> None:
    item = {
        "originalKey": payload["originalKey"],
        "processedKey": payload["processedKey"],
        "timestamp": payload["timestamp"],
        "status": payload["status"],
        "processingDetails": payload["processingDetails"],
        "updatedAt": _utc_now_iso(),
    }
    _table().put_item(Item=item)


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    logger.info("Received SQS event with %s records", len(event.get("Records", [])))

    batch_failures: List[Dict[str, str]] = []

    for record in event.get("Records", []):
        message_id = record.get("messageId", "unknown")
        try:
            payload = parse_message(record["body"])
            persist_metadata(payload)
        except (ValueError, json.JSONDecodeError) as exc:
            logger.exception("Invalid message format for messageId=%s", message_id)
            batch_failures.append({"itemIdentifier": message_id})
        except ClientError:
            logger.exception("DynamoDB write failed for messageId=%s", message_id)
            batch_failures.append({"itemIdentifier": message_id})

    return {
        "statusCode": 200,
        "batchItemFailures": batch_failures,
    }
