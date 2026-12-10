"""Connection health, zone/partition polling, token refresh and secret hygiene.

No network: a fake aiohttp session hands out fake WebSockets that speak the
Alula protocol as observed on a real Connect+ panel.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

import aiohttp
import pytest
from yarl import URL

import pyalula.client as client_mod
from pyalula import AlulaCommandTimeout, AlulaApiError, AlulaAuthError, AlulaClient, PartitionStatus

PANEL = "panel-id"
TOKEN = "SECRET-ACCESS-TOKEN-123"
REFRESH = "SECRET-REFRESH-TOKEN-456"

READY = {"channel": "*", "message": "ready", "sessionId": "s-1"}

# Real partitionStatus value from a Connect+ panel (trimmed)
REAL_PARTITION_VALUE = {
    "inCommunicatorDelay": False, "inEntryDelay": False, "inExitDelay": False,
    "openZones": False, "bypassedZones": False, "lowBatteryZones": True,
    "supervisoryZones": True, "tamperZones": False, "alarmZones": False,
    "armingProtest": False, "quickArmDisabled": False, "forceArmingDisabled": False,
}


class Msg:
    def __init__(self, data):
        self.type = aiohttp.WSMsgType.TEXT
        self.data = json.dumps(data)

    def json(self):
        return json.loads(self.data)


class FakeServerWS:
    """Fake ClientWebSocketResponse.

    ``responder(inner)`` gets each sent ``send`` body and returns a list of
    reply ``data`` dicts (each wrapped in an event envelope) or [].
    """

    def __init__(self, responder, send_ready=True):
        self.responder = responder
        self.sent: list[dict] = []
        self.closed = False
        self.queue: asyncio.Queue = asyncio.Queue()
        if send_ready:
            self.queue.put_nowait(READY)

    def push(self, data):
        self.queue.put_nowait({"channel": "device.helix", "event": {"data": data}})

    def drop(self, mark_closed=True):
        """Connection dies (network blip / heartbeat timeout)."""
        self.closed = mark_closed
        self.queue.put_nowait(None)

    async def close(self):
        self.closed = True
        self.queue.put_nowait(None)

    def exception(self):
        return None

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self.queue.get()
        if item is None:
            raise StopAsyncIteration
        return Msg(item)

    async def send_json(self, msg):
        if self.closed:
            raise ConnectionResetError("Cannot write to closing transport")
        self.sent.append(msg)
        inner = msg.get("send")
        if inner:
            for data in self.responder(inner) or []:
                self.push({**data, "requestId": data.get("requestId", inner.get("requestId"))})

    def sent_cmds(self):
        return [m["send"]["cmdrsp"] for m in self.sent if "send" in m]

    def requested_names(self):
        return [
            p["name"]
            for m in self.sent if m.get("send", {}).get("cmdrsp") == "requestMfd"
            for p in m["send"]["payload"]
        ]


class FakeSession:
    def __init__(self, responder):
        self.responder = responder
        self.sockets: list[FakeServerWS] = []
        self.connect_kwargs: list[dict] = []
        self.urls: list[str] = []
        self.closed = False
        self.connect_error: Exception | None = None

    async def ws_connect(self, url, **kwargs):
        self.urls.append(url)
        self.connect_kwargs.append(kwargs)
        if self.connect_error:
            raise self.connect_error
        ws = FakeServerWS(self.responder)
        self.sockets.append(ws)
        return ws

    async def close(self):
        self.closed = True


# --- panel behaviours ------------------------------------------------------

def nak(reason):
    return {"cmdrsp": "nak", "payload": {"nakReasons": [{"reason": reason}]}}


def connect_plus(inner):
    """What the Connect+ panel does: nak zones and keypad, answer partitionStatus."""
    cmd = inner["cmdrsp"]
    if cmd == "virtualKeypadInput":
        return [nak("Unsupported command")]
    if cmd == "requestMfd":
        names = [p["name"] for p in inner["payload"]]
        if "partitionStatus" in names:
            return [{"cmdrsp": "sendMfd", "payload": [{
                "name": "partitionStatus", "indexFirst": 0, "indexLast": 0,
                "items": [{"index": 0, "value": REAL_PARTITION_VALUE}],
            }]}]
        if "zoneStatus" in names:
            return [nak("Unknown panel data code")]
        if "panelDefinition" in names:
            return [{"cmdrsp": "sendMfd", "payload": [
                {"name": "panelDefinition", "value": {"maxZones": 6}},
                {"name": "highestUsedIndexes", "value": {"zoneIndex": 5}},
            ]}]
    if cmd == "partitionArmingLevelChange":
        return [{"cmdrsp": "ack", "payload": None}]
    return []


def zone_panel(inner):
    """A panel that answers zone requests with sendMfd (no requestId), naks partitionStatus."""
    cmd = inner["cmdrsp"]
    if cmd == "virtualKeypadInput":
        return [{"cmdrsp": "ack", "payload": None}]
    if cmd == "requestMfd":
        p = inner["payload"]
        names = [x["name"] for x in p]
        if "partitionStatus" in names:
            return [nak("Unknown panel data code")]
        if "zoneStatus" in names:
            first, last = p[0]["indexFirst"], p[0]["indexLast"]
            idx = range(first, last + 1)
            return [{"cmdrsp": "sendMfd", "requestId": None, "payload": [
                {"name": "zoneConfiguration", "items": [
                    {"index": i, "value": {"zoneName": f"Door {i}", "deviceType": "DWS"}} for i in idx]},
                {"name": "zoneStatus", "items": [
                    {"index": i, "value": {"open": i == 1, "bypassed": False}} for i in idx]},
            ]}]
        if "panelDefinition" in names:
            return [{"cmdrsp": "sendMfd", "payload": [
                {"name": "panelDefinition", "value": {"maxZones": 6}},
                {"name": "highestUsedIndexes", "value": {"zoneIndex": 2}},
            ]}]
    return [{"cmdrsp": "ack", "payload": None}]


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(client_mod, "WS_RESPONSE_TIMEOUT", 0.3)
    monkeypatch.setattr(client_mod, "WS_CONNECT_TIMEOUT", 1)


def make_client(responder) -> tuple[AlulaClient, FakeSession]:
    c = AlulaClient()
    session = FakeSession(responder)
    c._session = session
    c._access_token = TOKEN
    c._refresh_token = REFRESH
    c._token_expires_at = time.monotonic() + 3600
    c._panel_id = PANEL
    c._user_id = "user-id"
    return c, session


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


# --- 1. connection health ----------------------------------------------------

async def test_connect_uses_heartbeat_and_subscribes(fast):
    c, session = make_client(connect_plus)
    await c.connect_ws()
    assert c.ws_connected
    assert session.connect_kwargs[0]["heartbeat"] == client_mod.WS_HEARTBEAT
    ws = session.sockets[0]
    subs = [m["channel"] for m in ws.sent if "subscribe" in m]
    assert subs == ["device.status", "device.helix", "device.keypad"]
    assert c._max_zones == 6 and c._highest_zone_index == 5
    await c.close()


async def test_connect_does_not_sleep_when_panel_definition_arrives(monkeypatch):
    monkeypatch.setattr(client_mod, "WS_RESPONSE_TIMEOUT", 5)
    c, _ = make_client(connect_plus)
    t0 = time.monotonic()
    await c.connect_ws()
    assert time.monotonic() - t0 < 1
    await c.close()


async def test_receive_loop_exit_marks_connection_dead_and_reconnects(fast):
    c, session = make_client(connect_plus)
    await c.connect_ws()
    first = session.sockets[0]
    first.drop(mark_closed=False)  # half-open: aiohttp hasn't flagged it closed
    await settle()
    assert not c.ws_connected

    await c.disarm()  # _ensure_ws reconnects transparently
    assert len(session.sockets) == 2
    second = session.sockets[1]
    assert "partitionArmingLevelChange" in second.sent_cmds()
    assert "partitionArmingLevelChange" not in first.sent_cmds()
    assert first.closed  # stale socket closed during reconnect
    subs = [m["channel"] for m in second.sent if "subscribe" in m]
    assert subs == ["device.status", "device.helix", "device.keypad"]
    await c.close()


async def test_pending_command_fails_fast_when_socket_dies(fast):
    def silent_arm(inner):
        return [] if inner["cmdrsp"] == "partitionArmingLevelChange" else connect_plus(inner)

    c, session = make_client(silent_arm)
    await c.connect_ws()
    task = asyncio.create_task(c.arm("away"))
    await settle()
    assert c._pending_commands  # waiting for ack
    session.sockets[0].drop()
    # Sent but never confirmed: reported as unconfirmed, quickly.
    with pytest.raises(AlulaCommandTimeout):
        await asyncio.wait_for(task, 1)  # not COMMAND_TIMEOUT (10 s)
    assert c._pending_commands == {}
    await c.close()


async def test_close_fails_pending_and_cancels_loop(fast):
    def silent_arm(inner):
        return [] if inner["cmdrsp"] == "partitionArmingLevelChange" else connect_plus(inner)

    c, session = make_client(silent_arm)
    await c.connect_ws()
    loop_task = c._ws_task
    task = asyncio.create_task(c.arm("away"))
    await settle()
    await c.close()
    with pytest.raises(AlulaApiError):
        await asyncio.wait_for(task, 1)
    assert loop_task.done()
    assert session.sockets[0].closed and session.closed
    assert not c.ws_connected
    with pytest.raises(AlulaApiError):
        await c.connect_ws()  # closed client doesn't reopen sockets


async def test_concurrent_ensure_ws_opens_one_socket(fast):
    c, session = make_client(connect_plus)
    await asyncio.gather(c._ensure_ws(), c._ensure_ws(), c.connect_ws())
    assert len(session.sockets) == 1
    await c.close()


async def test_malformed_message_does_not_kill_receive_loop(fast):
    c, session = make_client(connect_plus)
    await c.connect_ws()
    ws = session.sockets[0]
    ws.queue.put_nowait({"event": "not-a-dict"})
    ws.queue.put_nowait({"event": {"data": {"cmdrsp": "sendMfd", "payload": "garbage"}}})
    await settle()
    assert c.ws_connected
    await c.close()


async def test_ready_timeout_raises_api_error_and_cleans_up(monkeypatch):
    monkeypatch.setattr(client_mod, "WS_CONNECT_TIMEOUT", 0.1)
    c, session = make_client(connect_plus)

    async def no_ready(url, **kw):
        ws = FakeServerWS(connect_plus, send_ready=False)
        session.sockets.append(ws)
        return ws

    session.ws_connect = no_ready
    with pytest.raises(AlulaApiError, match="ready"):
        await c.connect_ws()
    assert session.sockets[0].closed
    assert c._ws is None and c._ws_task is None


async def test_close_during_connect_leaves_no_socket(fast):
    c, session = make_client(connect_plus)
    orig = session.ws_connect

    async def slow_connect(url, **kw):
        ws = await orig(url, **kw)
        await asyncio.sleep(0.05)
        return ws

    session.ws_connect = slow_connect
    task = asyncio.create_task(c.connect_ws())
    await asyncio.sleep(0.01)
    await c.close()
    with pytest.raises(AlulaApiError):
        await asyncio.wait_for(task, 1)
    assert session.sockets[0].closed
    assert c._ws is None and not c.ws_connected


async def test_close_while_waiting_for_ready(monkeypatch):
    monkeypatch.setattr(client_mod, "WS_CONNECT_TIMEOUT", 1)
    c, session = make_client(connect_plus)

    async def no_ready(url, **kw):
        ws = FakeServerWS(connect_plus, send_ready=False)
        session.sockets.append(ws)
        return ws

    session.ws_connect = no_ready
    task = asyncio.create_task(c.connect_ws())
    await settle()
    await c.close()
    with pytest.raises(AlulaApiError):
        await asyncio.wait_for(task, 1)
    assert session.sockets[0].closed


# --- 2. zone polling -----------------------------------------------------------

async def test_zone_nak_marks_unsupported_and_stops_polling(fast, monkeypatch, caplog):
    monkeypatch.setattr(client_mod, "WS_RESPONSE_TIMEOUT", 5)
    c, session = make_client(connect_plus)
    with caplog.at_level(logging.INFO, logger="pyalula.client"):
        await c.connect_ws()
        t0 = time.monotonic()
        assert await c.fetch_zone_statuses() == []
        assert time.monotonic() - t0 < 1  # didn't sleep out the 5 s
        assert c.zones_supported is False
        ws = session.sockets[0]
        n_zone_requests = ws.requested_names().count("zoneStatus")
        assert n_zone_requests == 2  # indexes 0..5 in batches of 3

        for _ in range(3):
            t0 = time.monotonic()
            await c.fetch_zone_statuses()
            assert time.monotonic() - t0 < 1
    assert ws.requested_names().count("zoneStatus") == n_zone_requests  # no more asked
    assert caplog.text.count("zone polling is disabled") == 1
    await c.close()


async def test_zone_partial_nak_does_not_disable(fast):
    calls = {"n": 0}

    def responder(inner):
        if inner["cmdrsp"] == "requestMfd" and inner["payload"][0]["name"] == "zoneConfiguration":
            calls["n"] += 1
            return [nak("Unknown panel data code")] if calls["n"] == 1 else []
        return connect_plus(inner)

    c, _ = make_client(responder)
    await c.connect_ws()
    await c.fetch_zone_statuses()
    assert c.zones_supported is None
    await c.close()


async def test_other_nak_reason_does_not_disable(fast):
    def responder(inner):
        if inner["cmdrsp"] == "requestMfd" and inner["payload"][0]["name"] == "zoneConfiguration":
            return [nak("Panel busy")]
        return connect_plus(inner)

    c, _ = make_client(responder)
    await c.connect_ws()
    await c.fetch_zone_statuses()
    assert c.zones_supported is None
    await c.close()


async def test_zone_panel_still_works(fast):
    c, session = make_client(zone_panel)
    await c.connect_ws()
    zones = await c.fetch_zone_statuses()
    assert c.zones_supported is True
    assert [(z.id, z.name, z.is_open) for z in zones] == [
        ("0", "Door 0", False), ("1", "Door 1", True), ("2", "Door 2", False)]
    await c.fetch_zone_statuses()
    ws = session.sockets[0]
    assert ws.requested_names().count("zoneStatus") == 2  # asked again next poll
    await c.close()


async def test_zone_panel_waits_full_timeout_like_before(fast):
    """sendMfd replies aren't correlated, so the old wait is preserved."""
    c, _ = make_client(zone_panel)
    await c.connect_ws()
    t0 = time.monotonic()
    await c.fetch_zone_statuses()
    assert time.monotonic() - t0 >= client_mod.WS_RESPONSE_TIMEOUT - 0.05
    await c.close()


async def test_keypad_input_not_resent_after_nak(fast, caplog):
    c, session = make_client(connect_plus)
    with caplog.at_level(logging.INFO, logger="pyalula.client"):
        await c.connect_ws()
        await settle()
        assert c.keypad_supported is False
        session.sockets[0].drop()
        await settle()
        await c.connect_ws()
    assert session.sockets[0].sent_cmds().count("virtualKeypadInput") == 1
    assert "virtualKeypadInput" not in session.sockets[1].sent_cmds()
    assert caplog.text.count("does not support virtualKeypadInput") == 1
    await c.close()


async def test_keypad_input_resent_when_supported(fast):
    c, session = make_client(zone_panel)
    await c.connect_ws()
    await settle()
    assert c.keypad_supported is True
    session.sockets[0].drop()
    await settle()
    await c.connect_ws()
    assert "virtualKeypadInput" in session.sockets[1].sent_cmds()
    await c.close()


async def test_socket_death_during_zone_wait_returns_promptly(fast, monkeypatch):
    monkeypatch.setattr(client_mod, "WS_RESPONSE_TIMEOUT", 5)

    def silent(inner):
        return [] if inner["cmdrsp"] == "requestMfd" and "zoneStatus" in str(inner) else connect_plus(inner)

    c, session = make_client(silent)
    await c.connect_ws()
    task = asyncio.create_task(c.fetch_zone_statuses())
    await settle()
    session.sockets[0].drop()
    assert await asyncio.wait_for(task, 1) == []
    assert c.zones_supported is None  # a dead socket is not a nak
    await c.close()


# --- 3. partitionStatus ------------------------------------------------------------

def test_partition_status_from_real_payload():
    ps = PartitionStatus.from_mfd(0, REAL_PARTITION_VALUE)
    assert ps.low_battery_zones and ps.supervisory_zones
    assert not (ps.in_exit_delay or ps.in_entry_delay or ps.alarm_zones or ps.open_zones)
    assert not (ps.is_arming or ps.is_pending or ps.is_triggered)
    ps = PartitionStatus.from_mfd(0, {"inExitDelay": True, "alarmZones": True})
    assert ps.is_arming and ps.is_triggered and not ps.is_pending


async def test_partition_status_parsed_and_attached(fast, monkeypatch):
    c, session = make_client(connect_plus)

    async def fake_get(url):
        return {"data": [{"id": PANEL, "attributes": {"friendlyName": "Home", "armingLevel": "stay"}}]}

    monkeypatch.setattr(c, "_get", fake_get)
    await c.connect_ws()
    await c.fetch_zone_statuses()
    assert c.partition_status_supported is True
    assert c.partition_status.low_battery_zones is True
    req = next(m["send"] for m in session.sockets[0].sent
               if m.get("send", {}).get("cmdrsp") == "requestMfd"
               and m["send"]["payload"][0]["name"] == "partitionStatus")
    assert req["payload"] == [{"name": "partitionStatus", "indexFirst": 0, "indexLast": 0}]

    panel = await c.get_panel_status()
    assert panel.arm_state.value == "stay"  # REST remains the source of truth
    assert panel.partition_status is c.partition_status
    await c.close()


async def test_partition_status_nak_is_graceful(fast):
    c, session = make_client(zone_panel)
    await c.connect_ws()
    await c.fetch_zone_statuses()
    assert c.partition_status_supported is False
    assert c.partition_status is None
    await c.fetch_zone_statuses()
    assert session.sockets[0].requested_names().count("partitionStatus") == 1
    await c.close()


async def test_partition_status_silent_panel_gives_up(fast):
    def responder(inner):
        if inner["cmdrsp"] == "requestMfd" and inner["payload"][0]["name"] == "partitionStatus":
            return []
        return connect_plus(inner)

    c, session = make_client(responder)
    await c.connect_ws()
    for _ in range(client_mod.PARTITION_SILENT_POLL_LIMIT + 2):
        await c.fetch_zone_statuses()
    assert c.partition_status_supported is False
    n = session.sockets[0].requested_names().count("partitionStatus")
    assert n == client_mod.PARTITION_SILENT_POLL_LIMIT
    t0 = time.monotonic()
    await c.fetch_zone_statuses()  # nothing left to ask: returns immediately
    assert time.monotonic() - t0 < 0.1
    await c.close()


# --- 4. token refresh -------------------------------------------------------------

def expiring_client():
    c = AlulaClient()
    c._access_token = "old"
    c._refresh_token = REFRESH
    c._token_expires_at = time.monotonic() + 10  # inside the refresh buffer
    return c


async def test_concurrent_refresh_happens_once(monkeypatch):
    c = expiring_client()
    calls = []

    async def fake_token_request(payload):
        calls.append(payload["grant_type"])
        await asyncio.sleep(0.05)
        return {"access_token": "new", "expires_in": 900}

    monkeypatch.setattr(c, "_token_request", fake_token_request)
    await asyncio.gather(*(c._maybe_refresh_token() for _ in range(5)))
    assert calls == ["refresh_token"]
    assert c._access_token == "new"


async def test_rejected_refresh_raises_auth_error_and_clears_tokens(monkeypatch):
    c = expiring_client()

    async def rejected(payload):
        raise AlulaAuthError("Auth failed: invalid_grant")

    monkeypatch.setattr(c, "_token_request", rejected)
    with pytest.raises(AlulaAuthError):
        await c._maybe_refresh_token()
    assert c._access_token is None and c._refresh_token is None
    with pytest.raises(AlulaAuthError):
        await c._maybe_refresh_token()  # still a clean auth error, not a crash


async def test_transient_refresh_failure_keeps_valid_token(monkeypatch):
    c = expiring_client()

    async def offline(payload):
        raise AlulaApiError("Cannot reach Alula token endpoint: DNS timeout")

    monkeypatch.setattr(c, "_token_request", offline)
    await c._maybe_refresh_token()  # token still valid for 10 s: carry on
    assert c._access_token == "old"

    c._token_expires_at = time.monotonic() - 1
    with pytest.raises(AlulaApiError) as exc:
        await c._maybe_refresh_token()
    assert not isinstance(exc.value, AlulaAuthError)


async def test_no_refresh_token_raises_auth_error():
    c = expiring_client()
    c._refresh_token = None
    with pytest.raises(AlulaAuthError):
        await c._maybe_refresh_token()


class FakeResp:
    def __init__(self, status, body):
        self.status = status
        self.ok = status < 400
        self._body = body

    async def json(self, **_):
        return self._body

    async def text(self):
        return json.dumps(self._body)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class RestSession:
    closed = False

    def __init__(self, get_responses, post_responses=()):
        self.get_responses = list(get_responses)
        self.post_responses = list(post_responses)
        self.get_auth = []

    def get(self, url, headers=None):
        self.get_auth.append(headers["Authorization"])
        r = self.get_responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def post(self, url, **kw):
        return self.post_responses.pop(0)


async def test_401_refreshes_once_and_retries():
    c = AlulaClient()
    c._access_token, c._refresh_token = "old", REFRESH
    c._token_expires_at = time.monotonic() + 3600
    c._session = RestSession(
        [FakeResp(401, {}), FakeResp(200, {"data": {"id": "u"}})],
        [FakeResp(200, {"access_token": "new", "expires_in": 900})],
    )
    assert await c._get("https://example/x") == {"data": {"id": "u"}}
    assert c._session.get_auth == ["Bearer old", "Bearer new"]


async def test_network_error_becomes_api_error():
    c = AlulaClient()
    c._access_token = "t"
    c._token_expires_at = time.monotonic() + 3600
    c._session = RestSession([aiohttp.ClientConnectionError("Timeout while contacting DNS servers")])
    with pytest.raises(AlulaApiError, match="DNS"):
        await c._get("https://example/x")


async def test_bad_refresh_token_response_is_auth_error():
    c = expiring_client()
    c._session = RestSession([], [FakeResp(400, {"error": "invalid_grant"})])
    with pytest.raises(AlulaAuthError, match="invalid_grant"):
        await c._maybe_refresh_token()


# --- 5. secrets never logged -----------------------------------------------------------

async def test_token_never_logged_during_session(fast, caplog):
    c, session = make_client(connect_plus)
    with caplog.at_level(logging.DEBUG):
        await c.connect_ws()
        await c.fetch_zone_statuses()
        await c.arm("away")
        session.sockets[0].drop()
        await settle()
        await c.disarm()
        await c.close()
    assert TOKEN in session.urls[0]  # it is sent...
    assert TOKEN not in caplog.text  # ...but never logged
    assert REFRESH not in caplog.text


async def test_ws_connect_error_does_not_leak_token(fast, caplog):
    c, session = make_client(connect_plus)
    url = f"{client_mod.WS_URL}?access_token={TOKEN}"
    session.connect_error = aiohttp.WSServerHandshakeError(
        request_info=aiohttp.RequestInfo(url=URL(url), method="GET", headers={}, real_url=URL(url)),
        history=(), status=403, message="Invalid response status",
    )
    assert TOKEN in str(session.connect_error)  # the raw aiohttp error does leak it
    with caplog.at_level(logging.DEBUG), pytest.raises(AlulaApiError) as exc:
        await c.connect_ws()
    assert TOKEN not in str(exc.value)
    assert exc.value.__cause__ is None and exc.value.__suppress_context__
    assert "403" in str(exc.value)
    assert TOKEN not in caplog.text


def test_scrub_masks_tokens_in_urls():
    c = AlulaClient()
    c._access_token = TOKEN
    assert c._scrub(f"wss://x/ws/v1?access_token={TOKEN}") == "wss://x/ws/v1?access_token=***"
    assert c._scrub("access_token=someOtherToken&x=1") == "access_token=***&x=1"


# --- 6. review fixes -------------------------------------------------------------

async def test_command_waits_for_handshake_to_finish(fast):
    """ws_connected is False mid-handshake; a command waits for ready + subscribe."""
    c, session = make_client(connect_plus)

    async def no_ready(url, **kw):
        ws = FakeServerWS(connect_plus, send_ready=False)
        session.sockets.append(ws)
        return ws

    session.ws_connect = no_ready
    connect = asyncio.create_task(c.connect_ws())
    await settle()
    assert c._ws is not None and not c.ws_connected  # socket open, not ready
    arm = asyncio.create_task(c.arm("away"))
    await settle()
    ws = session.sockets[0]
    assert "partitionArmingLevelChange" not in ws.sent_cmds()

    ws.queue.put_nowait(READY)
    await asyncio.wait_for(connect, 1)
    await asyncio.wait_for(arm, 1)
    assert len(session.sockets) == 1
    cmds_sent = ws.sent_cmds()
    assert cmds_sent[-1] == "partitionArmingLevelChange"
    first_cmd = next(i for i, m in enumerate(ws.sent) if "send" in m)
    assert all("subscribe" in m for m in ws.sent[:first_cmd])
    assert len([m for m in ws.sent if "subscribe" in m]) == 3
    await c.close()


async def test_partition_status_cleared_when_socket_dies(fast):
    c, session = make_client(connect_plus)
    await c.connect_ws()
    await c.fetch_zone_statuses()
    assert c.partition_status is not None
    session.sockets[0].drop()
    await settle()
    assert c.partition_status is None


async def test_partition_status_cleared_on_close(fast):
    c, _ = make_client(connect_plus)
    await c.connect_ws()
    await c.fetch_zone_statuses()
    assert c.partition_status is not None
    await c.close()
    assert c.partition_status is None


async def test_partition_status_cleared_when_poll_gets_no_reply(fast):
    answer = {"on": True}

    def responder(inner):
        if (inner["cmdrsp"] == "requestMfd"
                and inner["payload"][0]["name"] == "partitionStatus" and not answer["on"]):
            return []
        return connect_plus(inner)

    c, _ = make_client(responder)
    await c.connect_ws()
    await c.fetch_zone_statuses()
    assert c.partition_status is not None
    answer["on"] = False
    await c.fetch_zone_statuses()
    assert c.partition_status is None
    await c.close()


async def test_stale_partition_status_is_not_reported(fast, monkeypatch):
    c, _ = make_client(connect_plus)

    async def fake_get(url):
        return {"data": [{"id": PANEL, "attributes": {"armingLevel": "disarm"}}]}

    monkeypatch.setattr(c, "_get", fake_get)
    await c.connect_ws()
    await c.fetch_zone_statuses()
    assert c.partition_status is not None
    # Age the snapshot past the freshness window (no reply since).
    c._partition_statuses[0].received_at -= c.partition_status_max_age + 1
    assert c.partition_status is None
    panel = await c.get_panel_status()
    assert panel.partition_status is None
    await c.close()


def test_partition_status_freshness():
    ps = PartitionStatus(in_exit_delay=True)
    assert ps.is_fresh(60)
    old = PartitionStatus(in_exit_delay=True, received_at=time.monotonic() - 120)
    assert not old.is_fresh(60)


async def test_unknown_panel_id_raises(monkeypatch):
    from pyalula import AlulaPanelNotFoundError

    c = AlulaClient()
    c._access_token = TOKEN
    c._token_expires_at = time.monotonic() + 3600

    async def fake_get(url):
        return {"data": [
            {"id": "p1", "attributes": {"friendlyName": "A", "armingLevel": "away"}},
            {"id": "p2", "attributes": {"friendlyName": "B", "armingLevel": "stay"}},
        ]}

    monkeypatch.setattr(c, "_get", fake_get)
    with pytest.raises(AlulaPanelNotFoundError) as exc:
        await c.get_panel_status(panel_id="p3-typo")
    assert isinstance(exc.value, AlulaApiError)
    assert c._panel_id is None
    assert (await c.get_panel_status(panel_id="p2")).id == "p2"
    assert (await c.get_panel_status()).id == "p1"  # default: first panel


# --- review round 2 -----------------------------------------------------------
async def test_login_after_close_raises(fast):
    """close() is terminal: a racing re-login must not reopen anything."""
    c, session = make_client(connect_plus)
    await c.close()
    with pytest.raises(AlulaApiError, match="closed"):
        await c.login("user@example.com", "pw")


async def test_no_new_session_after_close():
    c = AlulaClient()
    await c.close()
    with pytest.raises(AlulaApiError, match="closed"):
        c._get_session()
    assert c._session is None
