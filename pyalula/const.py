"""Constants for the Alula API — filled in from Phase 1 traffic capture."""

# -------------------------------------------------------------------
# Base URLs
# -------------------------------------------------------------------
BASE_URL = "https://api.alula.net"
WS_URL = "wss://api.alulaprod.com/ws/v1"

# -------------------------------------------------------------------
# OAuth2 — static client credentials shipped in the Alula mobile app.
# These are the same for all users and are not per-account secrets.
# -------------------------------------------------------------------
OAUTH_CLIENT_ID = "4ce837c4-08e2-11e7-aa3b-605718912297"
OAUTH_CLIENT_SECRET = "Uzka3sgLNDTaH3cQ"

# -------------------------------------------------------------------
# REST endpoint paths
# -------------------------------------------------------------------
PATH_TOKEN = "/oauth/token"
PATH_DEVICES_PANELS = "/rest/v1/devices?customOptions[omitRelationships]=true&filter[isPanel]=true&sort=friendlyName"
PATH_HELIX_USERS = "/rest/v1/helix/users"  # ?filter[deviceId]=<id>

# -------------------------------------------------------------------
# Arming level byte codes (from ArmingLevel enum + Firebase config)
# level1=disarm, level2=stay, level3=night, level4=away
# -------------------------------------------------------------------
ARM_LEVEL_DISARM = 1
ARM_LEVEL_STAY = 2
ARM_LEVEL_NIGHT = 3
ARM_LEVEL_AWAY = 4

# String values returned by the REST API in the armingLevel field
ARM_STATE_STRINGS = {
    "disarm": ARM_LEVEL_DISARM,
    "stay": ARM_LEVEL_STAY,
    "night": ARM_LEVEL_NIGHT,
    "away": ARM_LEVEL_AWAY,
}

# -------------------------------------------------------------------
# WebSocket — device.helix channel
# -------------------------------------------------------------------
WS_CHANNEL = "device.helix"
WS_ACTION_SEND = "send"

# Zones per batch request (matches web app behaviour; firmware drops large ranges)
ZONE_BATCH_SIZE = 3

# -------------------------------------------------------------------
# Timeouts / retry
# -------------------------------------------------------------------
REQUEST_TIMEOUT = 15       # seconds, REST calls
WS_CONNECT_TIMEOUT = 10    # seconds, WebSocket handshake
WS_RESPONSE_TIMEOUT = 5    # seconds, wait for panel push after zone request
WS_HEARTBEAT = 30          # seconds between WebSocket pings; no pong in half that = dead socket
TOKEN_REFRESH_BUFFER = 300  # refresh token this many seconds before expiry
COMMAND_TIMEOUT = 10        # seconds, wait for panel ack/nak after an arm/disarm command
# A partitionStatus snapshot older than this is ignored (about 2x a 30 s poll)
PARTITION_STATUS_MAX_AGE = 60

# -------------------------------------------------------------------
# Partition arming (what the official Alula Security app sends)
# -------------------------------------------------------------------
PARTITION_COUNT = 8         # partitions[] is a fixed-length boolean mask
ARM_LEVEL_NAMES = {1: "disarm", 2: "stay", 3: "night", 4: "away"}
