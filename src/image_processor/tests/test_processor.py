import io
import json
from unittest.mock import patch

from PIL import Image
import pytest

from src.image_processor.app import (
    build_processed_key,
    handler,
    process_image_bytes,
    validate_image_extension,
)


def _sample_png_bytes(width: int = 800, height: int = 400) -> bytes:
    img = Image.new("RGB", (width, height), color=(120, 10, 10))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_validate_image_extension_accepts_supported_types() -> None:
    assert validate_image_extension("photo.jpg") is True
    assert validate_image_extension("photo.jpeg") is True
    assert validate_image_extension("photo.png") is True


def test_validate_image_extension_rejects_unsupported_types() -> None:
    assert validate_image_extension("photo.gif") is False
    assert validate_image_extension("photo") is False


def test_build_processed_key_prefixes_name() -> None:
    assert build_processed_key("a/b/c.png") == "resized_a/b/c.png"


def test_process_image_bytes_resizes_while_preserving_ratio() -> None:
    raw = _sample_png_bytes(800, 400)

    output, details = process_image_bytes(raw, target_width=200, watermark_text="demo")

    assert details["originalSize"]["width"] == 800
    assert details["originalSize"]["height"] == 400
    assert details["newSize"]["width"] == 200
    assert details["newSize"]["height"] == 100
    assert details["durationMs"] >= 0

    out_img = Image.open(io.BytesIO(output))
    assert out_img.size == (200, 100)


def test_process_image_bytes_rejects_target_width_zero() -> None:
    raw = _sample_png_bytes(800, 400)

    with pytest.raises(ValueError):
        process_image_bytes(raw, target_width=0, watermark_text="demo")


@patch("src.image_processor.app._send_error_message")
def test_handler_sends_error_to_dlq_for_invalid_extension(mock_send_error_message) -> None:
    with patch.dict(
        "os.environ",
        {
            "SQS_QUEUE_URL": "http://example.com/success-queue",
            "DLQ_QUEUE_URL": "http://example.com/error-queue",
            "PROCESSED_BUCKET_NAME": "processed-bucket",
            "TARGET_WIDTH": "200",
            "WATERMARK_TEXT": "demo",
        },
        clear=True,
    ):
        event = {
            "Records": [
                {
                    "s3": {
                        "bucket": {"name": "input-bucket"},
                        "object": {"key": "bad-file.gif"},
                    }
                }
            ]
        }

        response = handler(event, None)

    assert response["statusCode"] == 207
    assert json.loads(response["body"]) == {"processedRecords": 0, "failedRecords": 1}
    mock_send_error_message.assert_called_once()
    dlq_url, payload = mock_send_error_message.call_args.args
    assert dlq_url == "http://example.com/error-queue"
    assert payload["originalKey"] == "bad-file.gif"
    assert payload["errorType"] == "ValueError"
