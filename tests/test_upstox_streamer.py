"""Unit tests for Upstox streamer decode helpers."""

from __future__ import annotations

from quantioa.broker import upstox_streamer


def test_decode_ws_message_string_json():
    payload = '{"type":"live_feed","feeds":{}}'
    result = upstox_streamer._decode_ws_message(payload)
    assert isinstance(result, dict)
    assert result["type"] == "live_feed"


def test_decode_ws_message_bytes_json():
    payload = b'{"update_type":"order","order_id":"abc"}'
    result = upstox_streamer._decode_ws_message(payload)
    assert isinstance(result, dict)
    assert result["update_type"] == "order"


def test_decode_ws_message_invalid_payload_returns_none():
    payload = b"\x80\x81\x82\x00\x01"
    result = upstox_streamer._decode_ws_message(payload)
    assert result is None
