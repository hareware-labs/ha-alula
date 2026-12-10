"""Tests for arm/disarm command handling (no network: a fake WebSocket replies).

Reply shapes mirror real traffic from an Alula Connect+ panel:
  ack: {"event": {"data": {"cmdrsp": "ack", "payload": None, "requestId": ...}}}
  nak: {"event": {"data": {"cmdrsp": "nak", "payload": {"nakReasons": [...]}, "requestId": ...}}}
"""

from __future__ import annotations

import asyncio
import logging

import pytest

from pyalula import AlulaClient, AlulaCommandError

PANEL = "panel-id"


class FakeWS:
    """Stands in for aiohttp's ClientWebSocketResponse.

    ``responder(inner)`` returns the reply ``data`` dict for a sent command
    (or None to stay silent). The reply is fed back through the client's
    message handler the way the real receive loop would.
    """

    def __init__(self, client: AlulaClient, responder):
        self.client = client
        self.responder = responder
        self.sent: list[dict] = []
        self.closed = False

    async def send_json(self, msg: dict) -> None:
        self.sent.append(msg)
        inner = msg.get("send") or {}
        data = self.responder(inner)
        if data is not None:
            data = {**data, "requestId": inner.get("requestId")}
            event = {"channel": "device.helix", "event": {"data": data}}
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.client._handle_ws_message(event))
            )


def ack(_inner):
    return {"cmdrsp": "ack", "payload": None}


def nak(reason, data=None):
    r = {"reason": reason}
    if data:
        r["data"] = data
    return {"cmdrsp": "nak", "payload": {"nakReasons": [r]}}


def unsupported_then(second):
    """Panel that rejects partitionArmingLevelChange, then replies with ``second``."""

    def responder(inner):
        if inner["cmdrsp"] == "partitionArmingLevelChange":
            return nak("Unsupported command")
        return second(inner)

    return responder


@pytest.fixture
def client(monkeypatch):
    c = AlulaClient()
    c._panel_id = PANEL
    c._user_id = "user-id"

    async def _noop():
        return None

    monkeypatch.setattr(c, "_ensure_ws", _noop)
    return c


def attach(client, responder) -> FakeWS:
    ws = FakeWS(client, responder)
    client._ws = ws
    return ws


def cmds(ws):
    return [m["send"]["cmdrsp"] for m in ws.sent]


async def test_arm_sends_partition_arming_level_change(client):
    ws = attach(client, ack)
    await client.arm("home")

    assert cmds(ws) == ["partitionArmingLevelChange"]
    assert ws.sent[0]["channel"] == "device.helix"
    send = ws.sent[0]["send"]
    assert send["deviceId"] == PANEL
    assert send["payload"] == {
        "armingLevel": "stay",
        "armingLevelValue": 2,
        "partitions": [True, False, False, False, False, False, False, False],
        "authType": "user",
        "userNumber": 0,
        "armSilent": False,
        "noEntryDelay": False,
        "forceArm": False,
        "silentProtest": False,
    }


@pytest.mark.parametrize(
    "mode,level,name", [("away", 4, "away"), ("night", 3, "night"), ("stay", 2, "stay")]
)
async def test_arm_modes(client, mode, level, name):
    ws = attach(client, ack)
    await client.arm(mode)
    payload = ws.sent[0]["send"]["payload"]
    assert (payload["armingLevelValue"], payload["armingLevel"]) == (level, name)


async def test_arm_partitions_mask(client):
    ws = attach(client, ack)
    await client.arm("away", partitions=[1, 3])
    assert ws.sent[0]["send"]["payload"]["partitions"][:4] == [True, False, True, False]


async def test_arm_rejects_disarm_mode(client):
    attach(client, ack)
    with pytest.raises(ValueError):
        await client.arm("disarm")


async def test_disarm_needs_no_pin(client):
    ws = attach(client, ack)
    await client.disarm()
    assert cmds(ws) == ["partitionArmingLevelChange"]
    payload = ws.sent[0]["send"]["payload"]
    assert (payload["armingLevelValue"], payload["armingLevel"]) == (1, "disarm")
    assert "pin" not in payload


async def test_nak_raises_command_error(client):
    attach(client, lambda inner: nak("Arming protest"))
    with pytest.raises(AlulaCommandError) as exc:
        await client.arm("away")
    assert "Arming protest" in str(exc.value)
    assert not exc.value.unsupported


async def test_arm_falls_back_to_legacy_write_mfd(client):
    """Panels that don't know partitionArmingLevelChange get the old command."""
    ws = attach(client, unsupported_then(ack))
    await client.arm("away")
    assert cmds(ws) == ["partitionArmingLevelChange", "writeMfd"]
    legacy = ws.sent[1]["send"]
    assert legacy["payload"][0]["name"] == "armingLevel"
    assert legacy["payload"][0]["value"]["armingLevelValue"] == 4
    assert legacy["requestId"] == "user-id"  # original behaviour preserved


async def test_connect_plus_legacy_nak_surfaces(client):
    """The real Connect+ reply to writeMfd armingLevel must not be swallowed."""
    real_reply = nak(
        "Multi-field",
        {"dataType": {"code": "47", "name": "armingLevel"}, "reason": "Unknown panel data code"},
    )
    attach(client, unsupported_then(lambda inner: real_reply))
    with pytest.raises(AlulaCommandError) as exc:
        await client.arm("stay")
    assert "Unknown panel data code" in str(exc.value)


async def test_disarm_falls_back_to_pin_when_unsupported(client):
    ws = attach(client, unsupported_then(ack))
    await client.disarm(pin="1234")
    assert cmds(ws) == ["partitionArmingLevelChange", "changeArmingLevelUsingCode"]
    assert ws.sent[1]["send"]["payload"]["pin"] == ["1", "2", "3", "4"]


async def test_disarm_without_pin_does_not_fall_back(client):
    ws = attach(client, lambda inner: nak("Unsupported command"))
    with pytest.raises(AlulaCommandError):
        await client.disarm()
    assert cmds(ws) == ["partitionArmingLevelChange"]


async def test_no_reply_times_out_without_error(client, caplog):
    ws = attach(client, lambda inner: None)
    inner = {"deviceId": PANEL, "cmdrsp": "partitionArmingLevelChange", "payload": {}}
    with caplog.at_level(logging.WARNING, logger="pyalula.client"):
        assert await client._send_command(inner, timeout=0.05) is None
    assert cmds(ws) == ["partitionArmingLevelChange"]
    assert "No reply from panel" in caplog.text
    assert client._pending_commands == {}


async def test_pin_is_redacted_in_debug_log(client, caplog):
    attach(client, unsupported_then(ack))
    with caplog.at_level(logging.DEBUG, logger="pyalula.client"):
        await client.disarm(pin="9876")
    assert "9876" not in caplog.text
    assert "'9', '8', '7', '6'" not in caplog.text
    assert "****" in caplog.text


async def test_unrelated_messages_do_not_resolve_commands(client):
    """Zone/keypad traffic, or replies for other requests, are ignored."""
    attach(client, lambda inner: None)
    fut = asyncio.get_running_loop().create_future()
    client._pending_commands["abc"] = fut
    await client._handle_ws_message(
        {"event": {"data": {"cmdrsp": "sendMfd", "payload": [], "requestId": "abc"}}}
    )
    await client._handle_ws_message({"event": {"data": {"cmdrsp": "ack", "requestId": "other"}}})
    assert not fut.done()
