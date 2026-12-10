"""AlulaClient — async client for the Alula alarm panel API.

Authentication:  OAuth2 password grant  →  POST /oauth/token
Panel state:     REST polling            →  GET /rest/v1/devices
Zone state:      WebSocket request/reply →  wss://api.alula.net/ws/v1
Arm / disarm:    WebSocket command       →  wss://api.alula.net/ws/v1
                 (partitionArmingLevelChange, with legacy fallbacks)
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from typing import Any

import aiohttp

from .const import (
    ARM_LEVEL_AWAY,
    ARM_LEVEL_NAMES,
    COMMAND_TIMEOUT,
    PARTITION_COUNT,
    PARTITION_STATUS_MAX_AGE,
    ARM_LEVEL_DISARM,
    ARM_LEVEL_NIGHT,
    ARM_LEVEL_STAY,
    BASE_URL,
    OAUTH_CLIENT_ID,
    OAUTH_CLIENT_SECRET,
    PATH_DEVICES_PANELS,
    PATH_TOKEN,
    REQUEST_TIMEOUT,
    TOKEN_REFRESH_BUFFER,
    WS_CHANNEL,
    WS_CONNECT_TIMEOUT,
    WS_HEARTBEAT,
    WS_RESPONSE_TIMEOUT,
    WS_URL,
    ZONE_BATCH_SIZE,
)

PATH_SELF = "/rest/v1/self"
from .models import AlarmPanel, ArmState, PartitionStatus, Zone, ZoneType

# Polls in a row with no reply at all to partitionStatus before we stop asking
PARTITION_SILENT_POLL_LIMIT = 3

# Matches the token in a URL query string, for scrubbing error text
_TOKEN_QUERY_RE = re.compile(r"((?:access|refresh)_token=)[^&\s'\"]+")

_LOGGER = logging.getLogger(__name__)


def _parse_device_type(device_type: str) -> "ZoneType":
    """Map Alula deviceType strings (e.g. 'DWS') to ZoneType enum."""
    t = device_type.upper()
    if t in ("DWS", "DOOR", "WINDOW"):
        return ZoneType.DOOR
    if t in ("PIR", "MOTION", "MD"):
        return ZoneType.MOTION
    if t in ("SMOKE", "SMOKE_DET"):
        return ZoneType.SMOKE
    if t in ("CO", "CO_DET"):
        return ZoneType.CO
    if t in ("GLASS", "GB", "GLASS_BREAK"):
        return ZoneType.GLASS_BREAK
    return ZoneType.OTHER


# Map public arm mode strings → byte codes the WebSocket expects
_ARM_MODE_MAP: dict[str, int] = {
    "disarm": ARM_LEVEL_DISARM,
    "stay": ARM_LEVEL_STAY,
    "home": ARM_LEVEL_STAY,
    "night": ARM_LEVEL_NIGHT,
    "away": ARM_LEVEL_AWAY,
}


class AlulaAuthError(Exception):
    """Invalid credentials or expired token.

    ``command_not_sent`` is True when the error was raised while preparing an
    arm/disarm command (token refresh / connect), i.e. before anything was
    sent to the panel, so the command can safely be retried after logging in
    again. False (the default) means "unknown": do not resend.
    """

    def __init__(self, *args: Any, command_not_sent: bool = False) -> None:
        super().__init__(*args)
        self.command_not_sent = command_not_sent


class _Unauthorized(AlulaAuthError):
    """HTTP 401 from a REST call (token rejected); triggers one refresh+retry."""


class AlulaApiError(Exception):
    """Unexpected API / network error."""


class AlulaPanelNotFoundError(AlulaApiError):
    """The requested panel id is not on this account."""


class AlulaCommandTimeout(AlulaApiError):
    """The panel did not acknowledge a command within COMMAND_TIMEOUT.

    The command may or may not have taken effect: re-poll the arm state.
    """


class AlulaCommandError(AlulaApiError):
    """The panel rejected a command (``nak``).

    ``reasons`` is the panel's ``nakReasons`` list, e.g.
    ``[{"reason": "Unsupported command"}]``.
    """

    def __init__(self, message: str, reasons: list | None = None) -> None:
        super().__init__(message)
        self.reasons = reasons or []

    @property
    def unsupported(self) -> bool:
        """True if the panel does not understand this command at all."""
        return _is_unsupported(self.reasons)


def _is_unsupported(reasons: list) -> bool:
    """True if nakReasons say the panel doesn't know the command / data code."""
    text = " ".join(_nak_text(r) for r in reasons).lower()
    return "unsupported command" in text or "unknown panel data code" in text


def _nak_reasons(reply: dict) -> list:
    payload = reply.get("payload")
    reasons = payload.get("nakReasons") if isinstance(payload, dict) else None
    return reasons if isinstance(reasons, list) else []


def _is_unsupported_nak(fut: asyncio.Future) -> bool:
    """A tracked request future that resolved with an "unsupported" nak."""
    reply = _reply_of(fut)
    return reply is not None and reply.get("cmdrsp") == "nak" and _is_unsupported(_nak_reasons(reply))


def _reply_of(fut: asyncio.Future | None) -> dict | None:
    """The ack/nak a tracked request future resolved with (None if pending/failed)."""
    if fut is None or not fut.done() or fut.cancelled() or fut.exception() is not None:
        return None
    return fut.result()


def _settled(fut: asyncio.Future) -> bool:
    """A tracked request that can't produce more data: nak'd, or the socket died.

    An ``ack`` is *not* settled: data (sendMfd) may still follow.
    """
    if not fut.done():
        return False
    reply = _reply_of(fut)
    return reply is None or reply.get("cmdrsp") == "nak"


def _nak_text(reason: Any) -> str:
    if isinstance(reason, dict):
        data = reason.get("data")
        if isinstance(data, dict) and data.get("reason"):
            return str(data["reason"])
        return str(reason.get("reason", reason))
    return str(reason)


def _redact(msg: dict) -> dict:
    """Copy of an outgoing WS message with any PIN masked, for logging."""
    send = msg.get("send")
    if isinstance(send, dict) and isinstance(send.get("payload"), dict) and "pin" in send["payload"]:
        payload = {**send["payload"], "pin": "****"}
        return {**msg, "send": {**send, "payload": payload}}
    return msg


class AlulaClient:
    """Async client for the Alula alarm panel API.

    Usage::

        async with AlulaClient() as client:
            await client.login("user@example.com", "password")
            panel = await client.get_panel_status()
            print(panel.arm_state)
            await client.arm("away")
            await client.disarm()
    """

    def __init__(self, base_url: str = BASE_URL, ws_url: str = WS_URL) -> None:
        self._base_url = base_url.rstrip("/")
        self._ws_url = ws_url
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._ws_task: asyncio.Task | None = None
        self._ws_ready: asyncio.Event = asyncio.Event()
        # True only once the handshake (ready + subscriptions) has finished
        self._ws_live = False

        # Token state
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._token_expires_at: float = 0.0
        self._user_id: str | None = None   # API user ID, needed for write commands

        # Latest zone data received from WebSocket
        self._zones: dict[str, Zone] = {}  # keyed by zone index string (0-based)
        self._zone_configs: dict[str, dict] = {}  # zone config data keyed by index

        # Previous keypad armed flag for transition detection
        self._prev_keypad_armed: bool | None = None

        # Panel metadata from panelDefinition (populated during init)
        self._max_zones: int = 64
        self._highest_zone_index: int | None = None  # from highestUsedIndexes

        # Panel id cache (filled after first get_panel_status)
        self._panel_id: str | None = None

        # Outstanding requests awaiting an ack/nak, keyed by requestId. Failed
        # with AlulaApiError if the socket dies, so no caller hangs.
        self._pending_commands: dict[str, asyncio.Future] = {}

        # Fire-and-forget requests whose ack/nak we still want to see: requestId -> cmdrsp
        self._watched_requests: dict[str, str] = {}

        # Waiters for sendMfd items by name (e.g. "partitionStatus")
        self._mfd_waiters: dict[str, list[asyncio.Future]] = {}

        # One connect at a time; one token refresh at a time
        self._connect_lock = asyncio.Lock()
        self._token_lock = asyncio.Lock()
        self._closing = False

        # What this panel answers, learned per session. None = not known yet.
        # False = the panel nak'd it as unsupported, so we stop asking.
        self.zones_supported: bool | None = None
        self.partition_status_supported: bool | None = None
        self.keypad_supported: bool | None = None
        self._partition_silent_polls = 0
        self._partition_statuses: dict[int, PartitionStatus] = {}
        # Snapshots older than this (seconds) are treated as absent. Set it to
        # about twice your poll interval.
        self.partition_status_max_age: float = PARTITION_STATUS_MAX_AGE

        # Optional callback fired when keypad indicates an arm state transition
        self.on_arm_state_change: callable | None = None

    @property
    def ws_connected(self) -> bool:
        """Whether the WebSocket is open, ready *and* its receive loop is running.

        A socket whose receive loop has exited (server close, heartbeat
        timeout, network error) counts as disconnected even if aiohttp has not
        flagged it closed yet, so callers reconnect instead of writing into it.
        A socket still in its handshake (before "ready" and the subscriptions)
        is not connected yet either.
        """
        return (
            self._ws_live
            and self._ws is not None
            and not self._ws.closed
            and self._ws_task is not None
            and not self._ws_task.done()
        )

    @property
    def partition_status(self) -> PartitionStatus | None:
        """Latest partitionStatus for partition 1 (index 0), if fresh.

        None if the panel never sent one, the last poll got no reply, the
        socket was lost since, or it is older than ``partition_status_max_age``.
        """
        status = self._partition_statuses.get(0)
        if status is None or not status.is_fresh(self.partition_status_max_age):
            return None
        return status

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    async def __aenter__(self) -> AlulaClient:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    async def close(self) -> None:
        """Stop the receive loop, close the WebSocket and the HTTP session.

        Any command still awaiting a reply fails with AlulaApiError. A
        connect_ws() in progress gives up instead of leaving a socket open.
        """
        self._closing = True
        await self._teardown_ws("Alula client closed")
        if self._session and not self._session.closed:
            await self._session.close()

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def login(self, username: str, password: str) -> None:
        """Authenticate with username/password and store the token."""
        if self._closing:
            # close() is terminal: a re-login racing an unload must not reopen
            # a session/socket that nothing will ever close.
            raise AlulaApiError("Alula client is closed")
        data = await self._token_request({
            "grant_type": "password",
            "username": username,
            "password": password,
            "client_id": OAUTH_CLIENT_ID,
            "client_secret": OAUTH_CLIENT_SECRET,
        })
        self._store_token(data)
        _LOGGER.debug("Alula login OK, token expires in %ds", data.get("expires_in", 0))
        # Fetch user ID needed for write commands
        self._user_id = await self._fetch_user_id()

    async def _refresh_access_token(self) -> None:
        if not self._refresh_token:
            raise AlulaAuthError("No refresh token available — call login() first")
        _LOGGER.debug("Refreshing Alula access token")
        data = await self._token_request({
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": OAUTH_CLIENT_ID,
            "client_secret": OAUTH_CLIENT_SECRET,
        })
        self._store_token(data)

    def _store_token(self, data: dict) -> None:
        token = data.get("access_token") if isinstance(data, dict) else None
        if not token:
            raise AlulaAuthError("Token response did not include an access_token")
        self._access_token = token
        expires_in: int = data.get("expires_in", 900)
        self._token_expires_at = time.monotonic() + expires_in
        self._refresh_token = data.get("refresh_token", self._refresh_token)

    def _token_valid_for(self) -> float:
        return self._token_expires_at - time.monotonic()

    async def _maybe_refresh_token(self) -> None:
        if self._token_valid_for() > TOKEN_REFRESH_BUFFER:
            return
        async with self._token_lock:
            # Another caller may have refreshed while we waited for the lock.
            if self._token_valid_for() > TOKEN_REFRESH_BUFFER:
                return
            await self._refresh_locked()

    async def _refresh_after_401(self, rejected_token: str | None) -> None:
        """Refresh because the server rejected ``rejected_token`` (HTTP 401)."""
        async with self._token_lock:
            if self._access_token and self._access_token != rejected_token:
                return  # someone already replaced the rejected token
            await self._refresh_locked()

    async def _refresh_locked(self) -> None:
        """Refresh the token; caller holds ``_token_lock``.

        - Refresh token rejected (or missing): forget the tokens and raise
          AlulaAuthError, so every later call fails the same clear way until
          login() is called again.
        - Transient failure (network/DNS, 5xx) while the current access token
          has not actually expired: log and keep using it; the next call
          retries the refresh. If it has expired, raise AlulaApiError (not an
          auth error: the credentials are fine, the network isn't).
        """
        try:
            await self._refresh_access_token()
        except AlulaAuthError:
            self._access_token = None
            self._refresh_token = None
            self._token_expires_at = 0.0
            raise
        except AlulaApiError as err:
            if self._access_token and self._token_valid_for() > 0:
                _LOGGER.warning(
                    "Alula token refresh failed (%s); using current token for now", err
                )
                return
            raise

    async def _fetch_user_id(self) -> str | None:
        try:
            data = await self._get(self._base_url + PATH_SELF)
            uid = data.get("data", {}).get("id")
            _LOGGER.debug("Alula user ID: %s", uid)
            return uid
        except Exception as exc:
            _LOGGER.warning("Could not fetch user ID: %s", exc)
            return None

    async def _token_request(self, payload: dict) -> dict:
        url = self._base_url + PATH_TOKEN
        try:
            async with self._get_session().post(
                url,
                data=payload,
                headers={"Accept": "application/json"},
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status in (400, 401):
                    try:
                        body = await resp.json(content_type=None)
                    except (ValueError, aiohttp.ClientError):
                        body = None
                    detail = (
                        body.get("error_description", body.get("error", body))
                        if isinstance(body, dict) else f"HTTP {resp.status}"
                    )
                    raise AlulaAuthError(f"Auth failed: {detail}")
                if not resp.ok:
                    raise AlulaApiError(f"Token endpoint returned {resp.status}")
                return await resp.json()
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise AlulaApiError(f"Cannot reach Alula token endpoint: {self._scrub(err)}") from None

    # ------------------------------------------------------------------
    # REST: panel status
    # ------------------------------------------------------------------

    async def get_panel_status(self, panel_id: str | None = None) -> AlarmPanel:
        """Return current panel arm state via REST polling.

        Also refreshes zone list from the last WebSocket data if available.
        """
        await self._maybe_refresh_token()
        url = self._base_url + PATH_DEVICES_PANELS
        data = await self._get(url)
        items = data.get("data", [])
        if not items:
            raise AlulaApiError("No panels found on this account")

        # If caller specified a panel_id, it must exist; otherwise use the first
        if panel_id:
            panel_data = next(
                (d for d in items if str(d.get("id")) == str(panel_id)), None
            )
            if panel_data is None:
                raise AlulaPanelNotFoundError(
                    f"Panel ID not found on this account ({len(items)} panel(s) available)"
                )
        else:
            panel_data = items[0]
        self._panel_id = str(panel_data["id"])
        zones = list(self._zones.values())
        panel = AlarmPanel.from_api(panel_data, zones=zones)
        panel.partition_status = self.partition_status
        return panel

    # ------------------------------------------------------------------
    # WebSocket: connect + receive loop
    # ------------------------------------------------------------------

    async def connect_ws(self) -> None:
        """Open the WebSocket, wait for ready, then subscribe to device channels.

        No-op if a healthy connection exists. A dead or half-closed connection
        is torn down first (pending commands fail with AlulaApiError) and a
        fresh one is opened. Concurrent callers share one connect.

        :raises AlulaApiError: if the socket can't be opened or never gets ready
        """
        await self._maybe_refresh_token()
        if self.ws_connected:
            return
        if not self._panel_id:
            raise AlulaApiError("Panel ID unknown — call get_panel_status() first")

        async with self._connect_lock:
            if self.ws_connected:
                return  # another caller connected while we waited
            if self._closing:
                raise AlulaApiError("Alula client is closed")
            await self._teardown_ws("Alula WebSocket reconnecting")
            try:
                await self._open_ws()
            except BaseException as err:
                await self._teardown_ws("Alula WebSocket connect failed")
                if isinstance(err, (aiohttp.ClientError, asyncio.TimeoutError)):
                    # aiohttp errors can carry the URL, and the URL carries the token.
                    raise AlulaApiError(
                        f"Cannot connect Alula WebSocket: {self._scrub(err)}"
                    ) from None
                raise

    async def _open_ws(self) -> None:
        # The token is only ever in ws_url; never log or raise with it.
        ws_url = f"{self._ws_url}?access_token={self._access_token}"
        _LOGGER.debug("Connecting Alula WebSocket: %s", self._ws_url)
        self._ws_ready = asyncio.Event()
        ws = await self._get_session().ws_connect(
            ws_url,
            # Ping every WS_HEARTBEAT s; no pong within half that closes the
            # socket, ending the receive loop, so a half-open connection after
            # a network blip is detected instead of silently eating commands.
            heartbeat=WS_HEARTBEAT,
            timeout=aiohttp.ClientWSTimeout(ws_close=WS_CONNECT_TIMEOUT),
        )
        self._ws = ws
        self._ws_task = task = asyncio.create_task(
            self._ws_receive_loop(ws), name="alula-ws-recv"
        )

        await self._wait_ready(task)
        if self._closing:
            raise AlulaApiError("Alula client closed while connecting")

        # Subscribe to device.status, device.helix, and device.keypad
        for channel in ("device.status", "device.helix", "device.keypad"):
            await self._ws_send({
                "channel": channel,
                "id": str(uuid.uuid4()),
                "subscribe": {"deviceId": self._panel_id},
            })

        # Enable virtual keypad push stream (triggers virtualKeypadOutput
        # events). Connect+ naks this "Unsupported command": don't resend then.
        if self.keypad_supported is not False:
            keypad_rid = str(uuid.uuid4())
            self._watched_requests[keypad_rid] = "virtualKeypadInput"
            await self._ws_send({
                "channel": WS_CHANNEL,
                "id": str(uuid.uuid4()),
                "send": {
                    "cmdrsp": "virtualKeypadInput",
                    "deviceId": self._panel_id,
                    "payload": {"enable": True},
                    "requestId": keypad_rid,
                },
            })

        # Request panel definition and highest used indexes so we know zone
        # count; wait until both arrive, the panel naks, or WS_RESPONSE_TIMEOUT.
        rid = str(uuid.uuid4())
        nak = self._track(rid)
        names = ("panelDefinition", "highestUsedIndexes")
        waiters = [self._expect_mfd(n) for n in names]
        try:
            await self._ws_send({
                "channel": WS_CHANNEL,
                "id": str(uuid.uuid4()),
                "send": {
                    "cmdrsp": "requestMfd",
                    "deviceId": self._panel_id,
                    "payload": [{"name": n} for n in names],
                    "requestId": rid,
                },
            })
            await self._wait_until(
                lambda: all(w.done() for w in waiters) or _settled(nak),
                [nak, *waiters],
                WS_RESPONSE_TIMEOUT,
            )
        finally:
            self._pending_commands.pop(rid, None)
            for name, w in zip(names, waiters):
                self._discard_mfd_waiter(name, w)

        if self._closing or self._ws is not ws:
            raise AlulaApiError("Alula WebSocket closed while connecting")
        self._ws_live = True
        _LOGGER.debug("Alula WebSocket connected and subscribed")

    async def _wait_ready(self, task: asyncio.Task) -> None:
        """Wait for the server's "ready" message (or the receive loop ending)."""
        ready = asyncio.ensure_future(self._ws_ready.wait())
        try:
            await asyncio.wait(
                {ready, task},
                timeout=WS_CONNECT_TIMEOUT,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            ready.cancel()
        if self._ws_task is not task:
            raise AlulaApiError("Alula WebSocket closed while connecting")
        if not self._ws_ready.is_set():
            if task.done():
                raise AlulaApiError("Alula WebSocket closed before it was ready")
            raise AlulaApiError("Timed out waiting for Alula WebSocket ready")

    async def _ws_receive_loop(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Background task: read WebSocket messages and dispatch them.

        However it ends (server close, heartbeat timeout, error), the
        connection is marked dead and pending commands are failed.
        """
        reason: str | None = "closed by server"
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = msg.json()
                    except ValueError:
                        _LOGGER.debug("Ignoring non-JSON Alula WebSocket message")
                        continue
                    try:
                        await self._handle_ws_message(data)
                    except Exception:  # one bad message must not kill the loop
                        _LOGGER.exception("Error handling Alula WebSocket message")
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    reason = f"error: {self._scrub(ws.exception())}"
                    break
                elif msg.type in (
                    aiohttp.WSMsgType.CLOSE,
                    aiohttp.WSMsgType.CLOSING,
                    aiohttp.WSMsgType.CLOSED,
                ):
                    break
        except asyncio.CancelledError:
            reason = None
            raise
        except Exception as exc:
            reason = f"receive loop died: {self._scrub(exc)}"
        finally:
            self._on_ws_lost(ws, reason)

    def _on_ws_lost(self, ws: Any, reason: str | None) -> None:
        """The receive loop for ``ws`` ended; mark it dead and fail waiters."""
        if ws is not self._ws:
            return  # a stale socket we already replaced or tore down
        if reason is None:
            _LOGGER.debug("Alula WebSocket receive loop cancelled")
        elif reason == "closed by server":
            _LOGGER.info("Alula WebSocket closed by server; will reconnect on next use")
        else:
            _LOGGER.warning(
                "Alula WebSocket connection lost (%s); will reconnect on next use", reason
            )
        self._ws_live = False
        self._ws_ready.clear()
        self._partition_statuses.clear()
        self._fail_pending("Alula WebSocket connection lost")

    async def _teardown_ws(self, reason: str) -> None:
        """Stop the receive loop, close the socket, fail pending commands."""
        task, ws = self._ws_task, self._ws
        self._ws_task = None
        self._ws = None
        self._ws_live = False
        self._ws_ready.clear()
        self._partition_statuses.clear()
        self._fail_pending(reason)
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            # asyncio.wait never raises the task's CancelledError, so our own
            # cancellation (if any) still propagates normally.
            await asyncio.wait({task})
        if ws is not None and not ws.closed:
            try:
                await ws.close()
            except Exception as exc:  # already broken; nothing more to do
                _LOGGER.debug("Error closing Alula WebSocket: %s", self._scrub(exc))

    def _fail_pending(self, reason: str) -> None:
        """Fail every request awaiting an ack/nak, so no caller hangs."""
        pending, self._pending_commands = self._pending_commands, {}
        self._watched_requests.clear()
        for fut in pending.values():
            if not fut.done():
                fut.set_exception(AlulaApiError(reason))
                # Mark retrieved: callers that stopped waiting (timeouts) must
                # not trigger "exception was never retrieved" noise.
                fut.exception()

    def _track(self, request_id: str) -> asyncio.Future:
        """Register a request whose ack/nak we want (resolved by _resolve_pending)."""
        fut = asyncio.get_running_loop().create_future()
        self._pending_commands[request_id] = fut
        return fut

    def _expect_mfd(self, name: str) -> asyncio.Future:
        """Future resolved when a sendMfd item called ``name`` is ingested."""
        fut = asyncio.get_running_loop().create_future()
        self._mfd_waiters.setdefault(name, []).append(fut)
        return fut

    def _discard_mfd_waiter(self, name: str, fut: asyncio.Future) -> None:
        waiters = self._mfd_waiters.get(name)
        if waiters and fut in waiters:
            waiters.remove(fut)
            if not waiters:
                del self._mfd_waiters[name]

    def _resolve_mfd_waiters(self, name: str) -> None:
        for fut in self._mfd_waiters.pop(name, []):
            if not fut.done():
                fut.set_result(True)

    @staticmethod
    async def _wait_until(predicate, futures: list, timeout: float) -> None:
        """Wait until ``predicate()`` is true or ``timeout`` elapses.

        Re-checks whenever one of ``futures`` completes. If all have completed
        and the predicate is still false, sleeps out the remaining time (the
        old fixed-sleep behaviour: data may still arrive untracked).
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        pending = {f for f in futures if not f.done()}
        while not predicate():
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            if not pending:
                await asyncio.sleep(remaining)
                return
            _, pending = await asyncio.wait(
                pending, timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )

    async def _handle_ws_message(self, msg: dict) -> None:
        """Dispatch an incoming WebSocket message."""
        _LOGGER.debug("WS <<<: %s", msg)

        # "ready" message — signal that subscriptions can now be sent
        if msg.get("message") == "ready" and "sessionId" in msg:
            _LOGGER.debug("WS ready, sessionId=%s", msg.get("sessionId"))
            self._ws_ready.set()
            return

        # Replies (ack/nak) to commands we are waiting on
        self._resolve_pending(msg)

        # All other messages: ingest zone/arm state data
        self._ingest_zone_data(msg)

    def _resolve_pending(self, msg: dict) -> None:
        event = msg.get("event")
        data = (event.get("data") if isinstance(event, dict) else None) or {}
        if not isinstance(data, dict) or data.get("cmdrsp") not in ("ack", "nak"):
            return
        request_id = data.get("requestId")
        fut = self._pending_commands.get(request_id)
        if fut is not None and not fut.done():
            fut.set_result(data)
        if self._watched_requests.pop(request_id, None) == "virtualKeypadInput":
            self._note_keypad_reply(data)

    def _note_keypad_reply(self, data: dict) -> None:
        if data.get("cmdrsp") == "ack":
            self.keypad_supported = True
        elif _is_unsupported(_nak_reasons(data)) and self.keypad_supported is None:
            self.keypad_supported = False
            _LOGGER.info(
                "Panel does not support virtualKeypadInput (%s); not requesting "
                "keypad pushes again this session",
                "; ".join(_nak_text(r) for r in _nak_reasons(data)),
            )

    def _ingest_zone_data(self, msg: dict) -> None:
        """Extract and cache zone/arm state from any WS message.

        Messages from the server arrive as:
          {"channel":"device.helix","id":"...","event":{"data":{"cmdrsp":"sendMfd","payload":[...]},...}}
        or for push events:
          {"channel":"device.helix","id":"...","event":{"data":{"cmdrsp":"virtualKeypadOutput","payload":{...}},...}}
        """
        # Unwrap event envelope
        event = msg.get("event", {})
        data = event.get("data", {}) if isinstance(event, dict) else {}
        if not isinstance(data, dict):
            return
        cmdrsp = data.get("cmdrsp", "")

        # sendMfd: response to requestMfd — payload is a list of named objects
        if cmdrsp == "sendMfd":
            payload = data.get("payload")
            for item in payload if isinstance(payload, list) else []:
                self._ingest_named_payload(item)
                if isinstance(item, dict):
                    self._resolve_mfd_waiters(item.get("name", ""))
            return

        # virtualKeypadOutput: pushed arm/display state from the panel
        if cmdrsp == "virtualKeypadOutput":
            kp = data.get("payload", {})
            if isinstance(kp, dict):
                self._update_arm_state_from_keypad(kp)
            return

        # Fallback: some servers push zone events at the top level (older firmware)
        self._ingest_named_payload(msg.get("payload", {}))

    def _ingest_named_payload(self, item: dict) -> None:
        """Parse a single payload entry from a sendMfd response.

        Entries use the items[] format:
          {"name": "zoneStatus", "indexFirst": 0, "indexLast": N,
           "items": [{"index": 0, "value": {...}}, ...]}
        """
        if not isinstance(item, dict):
            return
        name = item.get("name", "")

        if name in ("zoneConfiguration", "zoneStatus") and item.get("items"):
            if self.zones_supported is not True:
                _LOGGER.debug("Panel answers zone requests")
            self.zones_supported = True

        if name == "zoneConfiguration":
            for entry in item.get("items", []):
                idx = str(entry.get("index", "?"))
                cfg = entry.get("value", {})
                if not cfg:
                    continue
                self._zone_configs[idx] = cfg
                # Propagate name/type to existing zone object
                if idx in self._zones:
                    self._zones[idx].name = cfg.get("zoneName", self._zones[idx].name)
                    self._zones[idx].zone_type = _parse_device_type(cfg.get("deviceType", ""))

        elif name == "zoneStatus":
            for entry in item.get("items", []):
                idx = str(entry.get("index", "?"))
                value = entry.get("value", {})
                if not value:
                    continue
                cfg = self._zone_configs.get(idx, {})
                if idx not in self._zones:
                    zone_name = cfg.get("zoneName") or f"Zone {int(idx) + 1:02d}"
                    self._zones[idx] = Zone(
                        id=idx,
                        name=zone_name,
                        zone_type=_parse_device_type(cfg.get("deviceType", "")),
                        is_open=False,
                    )
                self._zones[idx].is_open = bool(value.get("open", False))
                self._zones[idx].is_bypassed = bool(value.get("bypassed", False))
                self._zones[idx].raw = value

        elif name == "partitionStatus":
            for entry in item.get("items") or []:
                value = entry.get("value") if isinstance(entry, dict) else None
                if not isinstance(value, dict) or not value:
                    continue
                try:
                    index = int(entry.get("index", 0))
                except (TypeError, ValueError):
                    continue
                self._partition_statuses[index] = PartitionStatus.from_mfd(
                    index, value, received_at=time.monotonic()
                )
                self.partition_status_supported = True
                self._partition_silent_polls = 0

        elif name == "panelDefinition":
            value = item.get("value", {})
            max_zones = value.get("maxZones")
            if max_zones:
                self._max_zones = int(max_zones)
                _LOGGER.debug("Panel maxZones=%d", self._max_zones)

        elif name == "highestUsedIndexes":
            value = item.get("value", {})
            # May be under "value" key directly or as a named field
            zone_idx = value.get("zoneIndex", value.get("zone"))
            if zone_idx is not None:
                self._highest_zone_index = int(zone_idx)
                _LOGGER.debug("Highest used zone index=%d", self._highest_zone_index)

        elif name in ("zoneUpdate", "zoneFault", "zoneRestore"):
            # Single-zone push (legacy flat format)
            value = item.get("value", item)
            try:
                zone = Zone.from_ws(value if isinstance(value, dict) else item)
                self._zones[zone.id] = zone
            except Exception:
                pass

    def _update_arm_state_from_keypad(self, kp: dict) -> None:
        """Detect arm-state transitions from virtualKeypadOutput and request a REST refresh.

        The keypad push is NOT used as authoritative state — REST ``armingLevel``
        is the sole source of truth.  We only watch for transitions (armed flag
        changing, or triggered indicators) and fire the callback so the HA
        coordinator triggers an immediate REST poll.
        """
        _LOGGER.debug("virtualKeypadOutput payload: %s", kp)
        armed = kp.get("armed", False)
        fire = kp.get("fire", False)
        alarm_memory = kp.get("alarmMemory", False)
        triggered = fire or alarm_memory

        # Detect transitions only — fire callback so coordinator does a REST poll
        prev = self._prev_keypad_armed
        self._prev_keypad_armed = armed

        if prev is not None and (armed != prev or triggered):
            _LOGGER.debug(
                "Keypad transition detected (armed: %s → %s, triggered: %s), requesting refresh",
                prev, armed, triggered,
            )
            if self.on_arm_state_change:
                self.on_arm_state_change()

    # ------------------------------------------------------------------
    # WebSocket: zone status request
    # ------------------------------------------------------------------

    async def fetch_zone_statuses(self, device_id: str | None = None) -> list[Zone]:
        """Request zone (and partition) statuses over WebSocket; return zones.

        Requests zoneConfiguration+zoneStatus in batches of 3 (matching the
        web app's behaviour) so the panel firmware doesn't drop large
        responses, plus ``partitionStatus`` as a separate request. Waits up to
        WS_RESPONSE_TIMEOUT for replies, but returns as soon as every request
        has been nak'd.

        Panels that nak every zone batch as unsupported (Alula Connect+:
        "Unknown panel data code") get ``zones_supported = False``; later
        calls then skip zone requests and the wait entirely. Same for
        ``partitionStatus`` (``partition_status_supported``).
        """
        dev_id = device_id or self._panel_id
        if not dev_id:
            raise AlulaApiError("Panel ID unknown — call get_panel_status() first")

        await self._ensure_ws()

        request_ids: list[str] = []
        zone_futs: list[asyncio.Future] = []
        part_reply: asyncio.Future | None = None
        part_data: asyncio.Future | None = None
        try:
            if self.partition_status_supported is not False:
                rid = str(uuid.uuid4())
                request_ids.append(rid)
                part_reply = self._track(rid)
                part_data = self._expect_mfd("partitionStatus")
                await self._ws_send({"channel": WS_CHANNEL, "id": str(uuid.uuid4()), "send": {
                    "deviceId": dev_id,
                    "cmdrsp": "requestMfd",
                    "payload": [{"name": "partitionStatus", "indexFirst": 0, "indexLast": 0}],
                    "requestId": rid,
                }})

            if self.zones_supported is not False:
                # Determine range to request
                max_index = self._highest_zone_index if self._highest_zone_index is not None \
                    else self._max_zones - 1

                # Send batched requests (3 zones per batch, matching the web app)
                for first in range(0, max_index + 1, ZONE_BATCH_SIZE):
                    last = min(first + ZONE_BATCH_SIZE - 1, max_index)
                    rid = str(uuid.uuid4())
                    request_ids.append(rid)
                    zone_futs.append(self._track(rid))
                    inner = {
                        "deviceId": dev_id,
                        "cmdrsp": "requestMfd",
                        "payload": [
                            {"name": "zoneConfiguration", "indexFirst": first, "indexLast": last},
                            {"name": "zoneStatus", "indexFirst": first, "indexLast": last},
                        ],
                        "requestId": rid,
                    }
                    await self._ws_send({"channel": WS_CHANNEL, "id": str(uuid.uuid4()), "send": inner})

            if not request_ids:
                return list(self._zones.values())

            def finished() -> bool:
                zones_done = all(_settled(f) for f in zone_futs)
                part_done = part_reply is None or part_data.done() or _settled(part_reply)
                return zones_done and part_done

            # Wait for panel responses (sendMfd arrives as pushed events; naks
            # carry our requestId so we can stop early when all are rejected)
            await self._wait_until(
                finished,
                [*zone_futs, *(f for f in (part_reply, part_data) if f is not None)],
                WS_RESPONSE_TIMEOUT,
            )
            self._learn_zone_support(dev_id, zone_futs)
            self._learn_partition_support(part_reply, part_data)
        finally:
            for rid in request_ids:
                self._pending_commands.pop(rid, None)
            if part_data is not None:
                self._discard_mfd_waiter("partitionStatus", part_data)

        return list(self._zones.values())

    def _learn_zone_support(self, dev_id: str, zone_futs: list[asyncio.Future]) -> None:
        """Every zone batch nak'd as unsupported: stop polling zones this session."""
        if not zone_futs or self.zones_supported is not None:
            return  # never downgrade a panel that has sent zone data
        if all(_is_unsupported_nak(f) for f in zone_futs):
            self.zones_supported = False
            reasons = _nak_reasons(zone_futs[0].result())
            _LOGGER.warning(
                "Panel %s rejected all %d zone requests (%s); zone polling is "
                "disabled for this session",
                dev_id, len(zone_futs), "; ".join(_nak_text(r) for r in reasons),
            )

    def _learn_partition_support(
        self, reply: asyncio.Future | None, data: asyncio.Future | None
    ) -> None:
        if reply is not None and not data.done():
            # Asked but not answered this poll: the old snapshot is no longer
            # current (it might still say "exit delay" long after it ended).
            self._partition_statuses.pop(0, None)
        if reply is None or data.done() or self.partition_status_supported is not None:
            return
        if _is_unsupported_nak(reply):
            self.partition_status_supported = False
            _LOGGER.info(
                "Panel does not support partitionStatus (%s); not requesting it "
                "again this session",
                "; ".join(_nak_text(r) for r in _nak_reasons(reply.result())),
            )
        elif not reply.done():
            # No reply at all (not even a nak). Give up after a few polls so a
            # silent panel doesn't cost a WS_RESPONSE_TIMEOUT wait forever.
            self._partition_silent_polls += 1
            if self._partition_silent_polls >= PARTITION_SILENT_POLL_LIMIT:
                self.partition_status_supported = False
                _LOGGER.info(
                    "Panel never answered partitionStatus (%d polls); not "
                    "requesting it again this session", self._partition_silent_polls,
                )

    # ------------------------------------------------------------------
    # WebSocket: arm / disarm
    # ------------------------------------------------------------------

    async def arm(self, mode: str, user_number: int = 0,
                  silent: bool = False, no_entry_delay: bool = False,
                  device_id: str | None = None,
                  partitions: list[int] | None = None) -> None:
        """Arm the panel.

        Sends ``partitionArmingLevelChange`` (what the official Alula Security
        app uses; required by Connect+ panels). If the panel replies that the
        command is unsupported, falls back to the legacy ``writeMfd armingLevel``.

        :param mode: 'away', 'home'/'stay', or 'night'
        :param user_number: helix user index (0 = master)
        :param silent: arm without sounding exit beeps
        :param no_entry_delay: bypass entry delay
        :param partitions: 1-based partition numbers to arm (default: [1])
        :raises AlulaCommandError: if the panel rejects the command
        :raises AlulaCommandTimeout: if the panel does not reply in time
        """
        level = _ARM_MODE_MAP.get(mode.lower())
        if level is None or level == ARM_LEVEL_DISARM:
            raise ValueError(
                f"Invalid arm mode {mode!r}. Use: away, stay/home, night"
            )
        try:
            await self._send_partition_arming_level(
                level, user_number, silent, no_entry_delay, device_id, partitions
            )
        except AlulaCommandError as err:
            # Only a nak means "not done"; a timeout (AlulaCommandTimeout) may
            # have armed the panel, so never follow it with a second command.
            if not err.unsupported:
                raise
            _LOGGER.debug("partitionArmingLevelChange unsupported; using legacy writeMfd")
            await self._send_arming_level(
                level, user_number, silent, no_entry_delay, device_id
            )

    async def disarm(self, pin: str | list[str] | None = None,
                     silent: bool = False, no_entry_delay: bool = False,
                     device_id: str | None = None,
                     partitions: list[int] | None = None) -> None:
        """Disarm the panel.

        Sends ``partitionArmingLevelChange`` (no PIN needed: the panel
        authorizes the logged-in account, as with the official app). If the
        panel reports the command as unsupported and a ``pin`` was given, falls
        back to the legacy ``changeArmingLevelUsingCode``.

        :param pin: optional user PIN ('1234' or ['1','2','3','4']); only used
            for the legacy fallback
        :raises AlulaCommandError: if the panel rejects the command
        :raises AlulaCommandTimeout: if the panel does not reply in time
        """
        try:
            await self._send_partition_arming_level(
                ARM_LEVEL_DISARM, 0, silent, no_entry_delay, device_id, partitions
            )
        except AlulaCommandError as err:
            if not (err.unsupported and pin):
                raise
            _LOGGER.debug("partitionArmingLevelChange unsupported; using legacy PIN disarm")
            await self._send_disarm_with_code(pin, silent, no_entry_delay, device_id)

    # ------------------------------------------------------------------
    # Command senders
    # ------------------------------------------------------------------

    async def _send_command(self, inner: dict, timeout: float | None = None) -> dict | None:
        """Send a device.helix command and wait for the panel's ack/nak.

        Returns the ack payload, or None if no reply arrived in time (the
        command may still have taken effect; callers should re-poll state).
        Use ``_send_confirmed`` for commands where no reply is a failure.

        :raises AlulaCommandError: on ``nak``
        """
        if timeout is None:
            timeout = COMMAND_TIMEOUT
        request_id = inner.setdefault("requestId", str(uuid.uuid4()))
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending_commands[request_id] = fut
        try:
            await self._ws_send({"channel": WS_CHANNEL, "id": str(uuid.uuid4()), "send": inner})
            try:
                reply = await asyncio.wait_for(fut, timeout)
            except asyncio.TimeoutError:
                _LOGGER.warning("No reply from panel to %s within %ss", inner.get("cmdrsp"), timeout)
                return None
            except AlulaApiError as err:
                # The command was sent; the socket died before a reply. It may
                # have reached the panel, so this is "unconfirmed", not "failed".
                _LOGGER.warning("Lost connection before the panel replied to %s: %s",
                                inner.get("cmdrsp"), err)
                return None
        finally:
            self._pending_commands.pop(request_id, None)

        if reply.get("cmdrsp") == "nak":
            reasons = (reply.get("payload") or {}).get("nakReasons") or []
            text = "; ".join(_nak_text(r) for r in reasons) or "rejected"
            raise AlulaCommandError(f"Panel rejected {inner.get('cmdrsp')}: {text}", reasons)
        return reply

    async def _send_confirmed(self, inner: dict) -> dict:
        """``_send_command`` that raises AlulaCommandTimeout when unanswered."""
        reply = await self._send_command(inner)
        if reply is None:
            raise AlulaCommandTimeout(
                f"Panel did not confirm {inner.get('cmdrsp')} within {COMMAND_TIMEOUT}s; "
                "check the arm state"
            )
        return reply

    async def _connect_for_command(self) -> None:
        """Ensure the WebSocket; an auth error here means nothing was sent."""
        try:
            await self._ensure_ws()
        except AlulaAuthError as err:
            err.command_not_sent = True
            raise

    async def _send_partition_arming_level(
        self,
        level: int,
        user_number: int,
        silent: bool,
        no_entry_delay: bool,
        device_id: str | None,
        partitions: list[int] | None,
    ) -> None:
        dev_id = device_id or self._panel_id
        if not dev_id:
            raise AlulaApiError("Panel ID unknown — call get_panel_status() first")
        await self._connect_for_command()

        wanted = set(partitions or [1])
        mask = [(i + 1) in wanted for i in range(PARTITION_COUNT)]
        inner = {
            "deviceId": dev_id,
            "cmdrsp": "partitionArmingLevelChange",
            "payload": {
                "armingLevel": ARM_LEVEL_NAMES[level],
                "armingLevelValue": level,
                "partitions": mask,
                "authType": "user",
                "userNumber": user_number,
                "armSilent": silent,
                "noEntryDelay": no_entry_delay,
                "forceArm": False,
                "silentProtest": False,
            },
        }
        await self._send_confirmed(inner)
        _LOGGER.debug("Panel accepted partitionArmingLevelChange %s", ARM_LEVEL_NAMES[level])

    async def _send_disarm_with_code(
        self,
        pin: str | list[str],
        silent: bool,
        no_entry_delay: bool,
        device_id: str | None,
    ) -> None:
        """Legacy disarm: ``changeArmingLevelUsingCode`` with the user PIN."""
        dev_id = device_id or self._panel_id
        if not dev_id:
            raise AlulaApiError("Panel ID unknown — call get_panel_status() first")
        await self._connect_for_command()

        pin_digits = list(pin) if isinstance(pin, str) else [str(d) for d in pin]
        inner = {
            "deviceId": dev_id,
            "cmdrsp": "changeArmingLevelUsingCode",
            "payload": {
                "armingLevelValue": ARM_LEVEL_DISARM,
                "armSilent": silent,
                "noEntryDelay": no_entry_delay,
                "pin": pin_digits,
            },
        }
        await self._send_confirmed(inner)

    async def _send_arming_level(
        self,
        level: int,
        user_number: int,
        silent: bool,
        no_entry_delay: bool,
        device_id: str | None,
    ) -> None:
        """Legacy arm: ``writeMfd armingLevel``."""
        dev_id = device_id or self._panel_id
        if not dev_id:
            raise AlulaApiError("Panel ID unknown — call get_panel_status() first")
        await self._connect_for_command()

        inner = {
            "deviceId": dev_id,
            "cmdrsp": "writeMfd",
            "payload": [{
                "name": "armingLevel",
                "value": {
                    "armingLevelValue": level,
                    "userNumber": user_number,
                    "armSilent": silent,
                    "noEntryDelay": no_entry_delay,
                },
            }],
            # A fresh id per command: the panel echoes it in its ack/nak, and a
            # shared id (the API user id, as before) let concurrent writes
            # resolve each other's replies.
            "requestId": str(uuid.uuid4()),
        }
        await self._send_confirmed(inner)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_session(self) -> aiohttp.ClientSession:
        if self._closing:
            raise AlulaApiError("Alula client is closed")
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
            )
        return self._session

    def _auth_headers(self) -> dict[str, str]:
        if not self._access_token:
            raise AlulaAuthError("Not authenticated — call login() first")
        return {"Authorization": f"Bearer {self._access_token}"}

    async def _get(self, url: str) -> Any:
        """GET with auth; on a 401 refresh the token once and retry."""
        token = self._access_token
        try:
            return await self._get_once(url)
        except _Unauthorized:
            if not self._refresh_token:
                raise
            _LOGGER.debug("Alula API returned 401; refreshing token and retrying once")
            await self._refresh_after_401(token)
            return await self._get_once(url)

    async def _get_once(self, url: str) -> Any:
        headers = {**self._auth_headers(), "Accept": "application/json"}
        try:
            async with self._get_session().get(url, headers=headers) as resp:
                return await self._handle_response(resp)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise AlulaApiError(f"Cannot reach Alula API: {self._scrub(err)}") from None

    def _scrub(self, text: Any) -> str:
        """``str(text)`` with any access/refresh token masked."""
        out = _TOKEN_QUERY_RE.sub(r"\1***", str(text))
        for secret in (self._access_token, self._refresh_token):
            if secret:
                out = out.replace(secret, "***")
        return out

    async def _ensure_ws(self) -> None:
        """Connect the WebSocket if it isn't open and healthy (reconnects a dead one).

        Goes through connect_ws(), which refreshes the token and serializes on
        the connect lock, so a command never runs during another caller's
        handshake.
        """
        await self.connect_ws()

    async def _ws_send(self, msg: dict) -> None:
        ws = self._ws
        if ws is None or ws.closed:
            raise AlulaApiError("WebSocket not connected")
        _LOGGER.debug("WS >>>: %s", _redact(msg))
        try:
            await ws.send_json(msg)
        except (aiohttp.ClientError, ConnectionError) as err:
            raise AlulaApiError(f"Alula WebSocket send failed: {self._scrub(err)}") from None

    @staticmethod
    async def _handle_response(resp: aiohttp.ClientResponse) -> Any:
        if resp.status == 401:
            raise _Unauthorized("Alula API returned 401 — token invalid or expired")
        if not resp.ok:
            text = await resp.text()
            raise AlulaApiError(f"Alula API {resp.status}: {text[:200]}")
        return await resp.json()
