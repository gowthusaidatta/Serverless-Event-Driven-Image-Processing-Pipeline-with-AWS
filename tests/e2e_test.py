import argparse
import io
import json
import time
from datetime import datetime, timezone

import boto3
from PIL import Image


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sample_png(width: int = 900, height: int = 600) -> bytes:
    image = Image.new("RGB", (width, height), color=(30, 120, 200))
    buff = io.BytesIO()
    image.save(buff, format="PNG")
    return buff.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(description="E2E test for image processing pipeline")
    parser.add_argument("--unique-id", required=True)
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--endpoint-url", default=None)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    args = parser.parse_args()

    input_bucket = f"input-image-bucket-{args.unique_id}"
    processed_bucket = f"processed-image-bucket-{args.unique_id}"
    original_key = f"test-{int(time.time())}.png"
    processed_key = f"resized_{original_key}"

    session_kwargs = {"region_name": args.region}
    if args.endpoint_url:
        session_kwargs["endpoint_url"] = args.endpoint_url

    s3 = boto3.client("s3", **session_kwargs)
    dynamodb = boto3.resource("dynamodb", **session_kwargs)
    table = dynamodb.Table("ImageMetadataTable")

    payload = _sample_png()
    s3.put_object(Bucket=input_bucket, Key=original_key, Body=payload, ContentType="image/png")
    print(json.dumps({"step": "uploaded", "key": original_key, "ts": _utc_now_iso()}))

    deadline = time.time() + args.timeout_seconds

    found_processed = False
    while time.time() < deadline:
        try:
            s3.head_object(Bucket=processed_bucket, Key=processed_key)
            found_processed = True
            break
        except Exception:
            time.sleep(2)

    if not found_processed:
        raise RuntimeError("Processed image was not found before timeout")

    print(json.dumps({"step": "processed_image_found", "key": processed_key, "ts": _utc_now_iso()}))

    found_metadata = None
    while time.time() < deadline:
        response = table.get_item(Key={"originalKey": original_key})
        if "Item" in response:
            found_metadata = response["Item"]
            break
        time.sleep(2)

    if not found_metadata:
        raise RuntimeError("Metadata row was not written before timeout")

    print(
        json.dumps(
            {
                "step": "metadata_found",
                "item": found_metadata,
                "ts": _utc_now_iso(),
            },
            default=str,
        )
    )

    assert found_metadata["processedKey"] == processed_key
    assert found_metadata["status"] == "SUCCESS"

    print(json.dumps({"step": "e2e_passed", "ts": _utc_now_iso()}))


if __name__ == "__main__":
    main()
