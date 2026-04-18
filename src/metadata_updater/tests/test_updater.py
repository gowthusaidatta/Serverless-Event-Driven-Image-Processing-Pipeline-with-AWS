import json
from unittest.mock import MagicMock, patch

import pytest

from src.metadata_updater.app import handler, parse_message, persist_metadata


def test_parse_message_success() -> None:
    body = json.dumps(
        {
            "originalKey": "input.png",
            "processedKey": "resized_input.png",
            "timestamp": "2026-01-01T00:00:00+00:00",
            "status": "SUCCESS",
            "processingDetails": {"durationMs": 50},
        }
    )

    parsed = parse_message(body)

    assert parsed["originalKey"] == "input.png"
    assert parsed["status"] == "SUCCESS"


def test_parse_message_missing_fields() -> None:
    body = json.dumps({"originalKey": "input.png"})

    with pytest.raises(ValueError):
        parse_message(body)


@patch("src.metadata_updater.app._table")
def test_persist_metadata_writes_item(mock_table_factory: MagicMock) -> None:
    mock_table = MagicMock()
    mock_table_factory.return_value = mock_table

    payload = {
        "originalKey": "input.png",
        "processedKey": "resized_input.png",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "status": "SUCCESS",
        "processingDetails": {"durationMs": 50},
    }

    persist_metadata(payload)

    mock_table.put_item.assert_called_once()
    written_item = mock_table.put_item.call_args.kwargs["Item"]
    assert written_item["originalKey"] == "input.png"
    assert written_item["processedKey"] == "resized_input.png"


@patch("src.metadata_updater.app.persist_metadata")
def test_handler_reports_batch_failure_for_invalid_message(mock_persist_metadata: MagicMock) -> None:
    event = {
        "Records": [
            {
                "messageId": "m-1",
                "body": json.dumps({"originalKey": "only-this-field"}),
            }
        ]
    }

    response = handler(event, None)

    assert response["statusCode"] == 200
    assert response["batchItemFailures"] == [{"itemIdentifier": "m-1"}]
    mock_persist_metadata.assert_not_called()
