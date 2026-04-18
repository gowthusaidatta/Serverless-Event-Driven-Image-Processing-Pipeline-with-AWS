import io
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Tuple
from urllib.parse import unquote_plus

import boto3
from PIL import Image, ImageDraw

logger = logging.getLogger()
logger.setLevel(logging.INFO)

s3_client = boto3.client("s3")
sqs_client = boto3.client("sqs")

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _split_ext(key: str) -> str:
    idx = key.rfind(".")
    if idx == -1:
        return ""
    return key[idx:].lower()


def validate_image_extension(key: str) -> bool:
    return _split_ext(key) in ALLOWED_EXTENSIONS


def build_processed_key(original_key: str) -> str:
    return f"resized_{original_key}"


def process_image_bytes(image_bytes: bytes, target_width: int, watermark_text: str) -> Tuple[bytes, Dict[str, Any]]:
    start = time.perf_counter()
    with Image.open(io.BytesIO(image_bytes)) as img:
        if img.format not in {"JPEG", "PNG"}:
            raise ValueError(f"Unsupported image format: {img.format}")

        original_width, original_height = img.size
        if target_width <= 0:
            raise ValueError("TARGET_WIDTH must be greater than 0")

        ratio = target_width / float(original_width)
        new_height = max(1, int(original_height * ratio))

        resized = img.resize((target_width, new_height))

        draw = ImageDraw.Draw(resized)
        text = watermark_text.strip() or "WATERMARK"

        x = 10
        y = max(5, new_height - 20)
        draw.text((x, y), text, fill=(255, 255, 255))

        output = io.BytesIO()
        output_format = "JPEG" if img.format == "JPEG" else "PNG"
        resized.save(output, format=output_format)

    duration_ms = int((time.perf_counter() - start) * 1000)

    details = {
        "originalSize": {"width": original_width, "height": original_height},
        "newSize": {"width": target_width, "height": new_height},
        "durationMs": duration_ms,
        "format": output_format,
    }

    return output.getvalue(), details


def _send_message(queue_url: str, payload: Dict[str, Any]) -> None:
    sqs_client.send_message(QueueUrl=queue_url, MessageBody=json.dumps(payload))


def _send_success_message(queue_url: str, payload: Dict[str, Any]) -> None:
    _send_message(queue_url, payload)


def _send_error_message(dlq_queue_url: str, payload: Dict[str, Any]) -> None:
    _send_message(dlq_queue_url, payload)


def _process_single_record(record: Dict[str, Any]) -> Dict[str, Any]:
    sqs_queue_url = os.environ["SQS_QUEUE_URL"]
    dlq_queue_url = os.environ["DLQ_QUEUE_URL"]
    processed_bucket = os.environ["PROCESSED_BUCKET_NAME"]
    target_width = int(os.environ.get("TARGET_WIDTH", "200"))
    watermark_text = os.environ.get("WATERMARK_TEXT", "")

    bucket = record["s3"]["bucket"]["name"]
    original_key = unquote_plus(record["s3"]["object"]["key"])
    processed_key = build_processed_key(original_key)

    if not validate_image_extension(original_key):
        raise ValueError("Only JPG/JPEG/PNG files are supported")

    image_obj = s3_client.get_object(Bucket=bucket, Key=original_key)
    image_bytes = image_obj["Body"].read()

    transformed_bytes, processing_details = process_image_bytes(
        image_bytes=image_bytes,
        target_width=target_width,
        watermark_text=watermark_text,
    )

    s3_client.put_object(
        Bucket=processed_bucket,
        Key=processed_key,
        Body=transformed_bytes,
        ContentType="image/jpeg" if processed_key.lower().endswith((".jpg", ".jpeg")) else "image/png",
    )

    payload = {
        "originalKey": original_key,
        "processedKey": processed_key,
        "timestamp": _utc_now_iso(),
        "status": "SUCCESS",
        "processingDetails": processing_details,
    }
    _send_success_message(sqs_queue_url, payload)

    return payload


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    logger.info("Received event: %s", json.dumps(event))
    records = event.get("Records", [])

    processed_count = 0
    error_count = 0

    for record in records:
        original_key = "unknown"
        try:
            original_key = unquote_plus(record["s3"]["object"]["key"])
            _process_single_record(record)
            processed_count += 1
        except Exception as exc:
            error_count += 1
            error_payload = {
                "originalKey": original_key,
                "errorType": exc.__class__.__name__,
                "errorMessage": str(exc),
                "timestamp": _utc_now_iso(),
            }
            logger.exception("Processing failed for key=%s", original_key)
            try:
                _send_error_message(os.environ["DLQ_QUEUE_URL"], error_payload)
            except Exception:
                logger.exception("Failed to publish error to DLQ for key=%s", original_key)

    status_code = 200 if error_count == 0 else 207
    body = {
        "processedRecords": processed_count,
        "failedRecords": error_count,
    }

    return {
        "statusCode": status_code,
        "body": json.dumps(body),
    }
