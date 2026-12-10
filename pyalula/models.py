"""Data models for the Alula API."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum

_LOGGER = logging.getLogger(__name__)


class ArmState(str, Enum):
    DISARMED = "disarm"
    ARMED_HOME = "stay"
    ARMED_AWAY = "away"
    ARMED_NIGHT = "night"
    TRIGGERED = "triggered"
    # armingLevel missing or not one we know: never guess "disarmed"
    UNKNOWN = "unknown"

    @classmethod
    def from_api(cls, value: object) -> ArmState:
        """Parse armingLevel string from the REST API (unknown -> UNKNOWN)."""
        if isinstance(value, str):
            try:
                state = cls(value.strip().lower())
            except ValueError:
                state = None
            if state is not None and state is not cls.UNKNOWN:
                return state
        key = repr(value)[:50]
        if key not in _WARNED_ARM_LEVELS:
            _WARNED_ARM_LEVELS.add(key)
            _LOGGER.warning(
                "Unrecognised Alula armingLevel %s; reporting the arm state as unknown",
                key,
            )
        return cls.UNKNOWN


# armingLevel values already warned about (log each once per process)
_WARNED_ARM_LEVELS: set[str] = set()


class ZoneType(str, Enum):
    DOOR = "door"
    WINDOW = "window"
    MOTION = "motion"
    SMOKE = "smoke"
    CO = "co"
    GLASS_BREAK = "glass_break"
    OTHER = "other"


@dataclass
class Zone:
    id: str            # e.g. "1", "2" — zone index
    name: str
    zone_type: ZoneType
    is_open: bool      # True = faulted/open/triggered
    is_bypassed: bool = False
    raw: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_ws(cls, data: dict) -> Zone:
        """Parse a zone entry from a WebSocket zoneStatus response.

        The response shape is inferred from the smali; update if it differs:
        {
          "index": 1,
          "name": "Front Door",
          "type": "door",           # may be absent
          "open": true,
          "bypassed": false
        }
        """
        index = data.get("index", data.get("zoneIndex", data.get("id", "?")))
        return cls(
            id=str(index),
            name=data.get("name", data.get("zoneName", f"Zone {index}")),
            zone_type=_parse_zone_type(data.get("type", data.get("zoneType", ""))),
            is_open=bool(data.get("open", data.get("faulted", data.get("status", 0)))),
            is_bypassed=bool(data.get("bypassed", data.get("bypass", False))),
            raw=data,
        )


def _parse_zone_type(raw: str) -> ZoneType:
    mapping = {
        "door": ZoneType.DOOR,
        "window": ZoneType.WINDOW,
        "motion": ZoneType.MOTION,
        "smoke": ZoneType.SMOKE,
        "co": ZoneType.CO,
        "glass": ZoneType.GLASS_BREAK,
        "glass_break": ZoneType.GLASS_BREAK,
    }
    return mapping.get(str(raw).lower(), ZoneType.OTHER)


# partitionStatus value keys (camelCase, as the panel sends them) -> attribute
_PARTITION_STATUS_FIELDS = {
    "inExitDelay": "in_exit_delay",
    "inEntryDelay": "in_entry_delay",
    "inCommunicatorDelay": "in_communicator_delay",
    "alarmZones": "alarm_zones",
    "openZones": "open_zones",
    "bypassedZones": "bypassed_zones",
    "tamperZones": "tamper_zones",
    "lowBatteryZones": "low_battery_zones",
    "supervisoryZones": "supervisory_zones",
    "armingProtest": "arming_protest",
}


@dataclass
class PartitionStatus:
    """One partition's live status from a ``partitionStatus`` requestMfd reply.

    Informational only: the REST ``armingLevel`` stays the source of truth for
    the arm state. These flags let a UI show arming / pending / triggered.
    """

    index: int = 0
    in_exit_delay: bool = False
    in_entry_delay: bool = False
    in_communicator_delay: bool = False
    alarm_zones: bool = False
    open_zones: bool = False
    bypassed_zones: bool = False
    tamper_zones: bool = False
    low_battery_zones: bool = False
    supervisory_zones: bool = False
    arming_protest: bool = False
    raw: dict = field(default_factory=dict, repr=False)
    # time.monotonic() when the panel sent this snapshot
    received_at: float = field(default_factory=time.monotonic)

    @classmethod
    def from_mfd(
        cls, index: int, value: dict, received_at: float | None = None
    ) -> PartitionStatus:
        """Parse one ``items[]`` entry value, e.g. ``{"inExitDelay": false, ...}``."""
        flags = {attr: bool(value.get(key, False)) for key, attr in _PARTITION_STATUS_FIELDS.items()}
        if received_at is None:
            received_at = time.monotonic()
        return cls(index=index, raw=value, received_at=received_at, **flags)

    @property
    def age(self) -> float:
        """Seconds since the panel sent this snapshot."""
        return time.monotonic() - self.received_at

    def is_fresh(self, max_age: float) -> bool:
        """True if this snapshot is at most ``max_age`` seconds old."""
        return self.age <= max_age

    @property
    def is_arming(self) -> bool:
        """Exit delay running (HA: ARMING)."""
        return self.in_exit_delay

    @property
    def is_pending(self) -> bool:
        """Entry delay running (HA: PENDING)."""
        return self.in_entry_delay

    @property
    def is_triggered(self) -> bool:
        """Zones in alarm (HA: TRIGGERED)."""
        return self.alarm_zones


@dataclass
class AlarmPanel:
    id: str
    name: str
    arm_state: ArmState
    zones: list[Zone] = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False)
    # Partition 1 status from the WebSocket, if the panel answers partitionStatus
    partition_status: PartitionStatus | None = None

    @classmethod
    def from_api(cls, data: dict, zones: list[Zone] | None = None) -> AlarmPanel:
        """Parse panel from REST GET /rest/v1/devices response data item."""
        attrs = data.get("attributes", data)
        raw_arming = attrs.get("armingLevel")
        _LOGGER.debug("REST armingLevel raw value: %r", raw_arming)
        arm_state = ArmState.from_api(raw_arming)
        _LOGGER.debug("REST arm_state parsed: %s", arm_state)
        return cls(
            id=str(data.get("id", "")),
            name=attrs.get("friendlyName", "Alula Panel"),
            arm_state=arm_state,
            zones=zones or [],
            raw=data,
        )
