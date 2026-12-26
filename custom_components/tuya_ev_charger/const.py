from __future__ import annotations

from datetime import timedelta
from enum import StrEnum

from homeassistant.const import Platform


class ConnectionFault(StrEnum):
    """Why a poll failed, as far as the network can tell.

    The three failure modes need completely different responses from the user,
    so they must not collapse into one "unreachable" message.
    """

    OK = "ok"
    # Nothing answers at the address: wrong IP, or the charger is powered off.
    UNREACHABLE = "unreachable"
    # The host answers but rejects the control port. A Tuya charger accepts a
    # single local connection, so something else is almost certainly holding it.
    REFUSED = "refused"
    # The port accepts us but the payload will not decrypt: the local_key was
    # rotated by a re-pairing.
    UNDECRYPTABLE = "undecryptable"


DOMAIN = "tuya_ev_charger"

# Schema version of `entry.data`. Bump it *and* add a migration step in
# `async_migrate_entry` whenever the shape of the stored data changes -- options
# do not count, they carry their own defaults.
CONFIG_ENTRY_VERSION = 1

ATTR_CHARGER_TOKEN = "tuya_ev_charger_token"
ATTR_CHARGER_ENTRY_ID = "tuya_ev_charger_entry_id"
ATTR_CHARGER_DEVICE_ID = "tuya_ev_charger_device_id"
ATTR_CARD_ROLE = "tuya_ev_charger_card_role"
ATTR_CARD_INDEX = "tuya_ev_charger_card_index"

CARD_ROLE_POWER = "power"
CARD_ROLE_CURRENT = "current"
CARD_ROLE_CHARGE_CURRENT = "charge_current"
CARD_ROLE_CHARGE_SESSION = "charge_session"
CARD_ROLE_FORCE_CHARGE = "force_charge"
CARD_ROLE_SURPLUS_MODE = "surplus_mode"
CARD_ROLE_SURPLUS_PROFILE = "surplus_profile"
CARD_ROLE_REGULATION_ACTIVE = "regulation_active"
CARD_ROLE_LAST_DECISION = "last_decision"
CARD_ROLE_SURPLUS_RAW = "surplus_raw"
CARD_ROLE_SURPLUS_EFFECTIVE = "surplus_effective"
CARD_ROLE_SURPLUS_DISCHARGE_OVER_LIMIT = "surplus_discharge_over_limit"
CARD_ROLE_SURPLUS_TARGET_CURRENT = "surplus_target_current"
CARD_ROLE_VOLTAGE = "voltage"
CARD_ROLE_TEMPERATURE = "temperature"
CARD_ROLE_WORK_STATE = "work_state"
CARD_ROLE_SELFTEST = "selftest"
CARD_ROLE_ALARM = "alarm"
CARD_ROLE_REBOOT = "reboot"
CARD_ROLE_SURPLUS_START_THRESHOLD = "surplus_start_threshold"
CARD_ROLE_SURPLUS_STOP_THRESHOLD = "surplus_stop_threshold"
CARD_ROLE_SCHEDULE_ENABLED = "schedule_enabled"
CARD_ROLE_SCHEDULE_START = "schedule_start"
CARD_ROLE_SCHEDULE_END = "schedule_end"

CARD_ROLE_INDEX: dict[str, int] = {
    CARD_ROLE_POWER: 10,
    CARD_ROLE_CURRENT: 20,
    CARD_ROLE_CHARGE_CURRENT: 30,
    CARD_ROLE_CHARGE_SESSION: 40,
    CARD_ROLE_FORCE_CHARGE: 45,
    CARD_ROLE_SURPLUS_MODE: 50,
    CARD_ROLE_SURPLUS_PROFILE: 60,
    CARD_ROLE_REGULATION_ACTIVE: 70,
    CARD_ROLE_LAST_DECISION: 80,
    CARD_ROLE_SURPLUS_RAW: 90,
    CARD_ROLE_SURPLUS_EFFECTIVE: 100,
    CARD_ROLE_SURPLUS_DISCHARGE_OVER_LIMIT: 110,
    CARD_ROLE_SURPLUS_TARGET_CURRENT: 120,
    CARD_ROLE_VOLTAGE: 130,
    CARD_ROLE_TEMPERATURE: 140,
    CARD_ROLE_WORK_STATE: 150,
    CARD_ROLE_SELFTEST: 160,
    CARD_ROLE_ALARM: 170,
    CARD_ROLE_REBOOT: 180,
    CARD_ROLE_SURPLUS_START_THRESHOLD: 190,
    CARD_ROLE_SURPLUS_STOP_THRESHOLD: 200,
    CARD_ROLE_SCHEDULE_ENABLED: 210,
    CARD_ROLE_SCHEDULE_START: 220,
    CARD_ROLE_SCHEDULE_END: 230,
}

CONF_CHARGER_PROFILE = "charger_profile"
CONF_CHARGER_PROFILE_JSON = "charger_profile_json"
CONF_CLOUD_API_KEY = "cloud_api_key"
CONF_CLOUD_API_SECRET = "cloud_api_secret"
CONF_CLOUD_REGION = "cloud_region"
CONF_CONTINUOUS_CURRENT = "continuous_current"
CONF_VEHICLES = "vehicles"
CONF_MAX_HOUSE_POWER_W = "max_house_power_w"
CONF_OFF_PEAK_WINDOWS = "off_peak_windows"
# Alternative to off-peak windows: an entity that already reports "off-peak now"
# (e.g. a tariff sensor whose schedule depends on weekday/weekend/holiday and so
# cannot be expressed as a fixed clock range). Authoritative over windows once set.
CONF_OFF_PEAK_SENSOR_ENTITY_ID = "off_peak_sensor_entity_id"
CONF_OFF_PEAK_SENSOR_INVERTED = "off_peak_sensor_inverted"
# Optional boolean: "today's peak hours are exceptionally expensive right now"
# (e.g. a template on a Tempo colour sensor, or a spot-price threshold). When
# true during peak hours, a departure deadline no longer overrides the wait.
# Source-agnostic on purpose -- the integration has no notion of any specific
# tariff scheme, only of this one boolean.
CONF_CRITICAL_PEAK_SENSOR_ENTITY_ID = "critical_peak_sensor_entity_id"
CONF_CRITICAL_PEAK_SENSOR_INVERTED = "critical_peak_sensor_inverted"
CONF_DEPARTURE_TIME = "departure_time"
CONF_DEPARTURE_ENERGY_KWH = "departure_energy_kwh"
# Prices per kWh, in whatever currency the user thinks in; the integration never
# converts, it only multiplies.
CONF_OFF_PEAK_PRICE = "off_peak_price"
CONF_PEAK_PRICE = "peak_price"
# Alternative to the two fixed prices: a sensor holding the price per kWh right
# now (a Tempo or dynamic-tariff sensor). Sampled while charging; once set, the
# fixed prices are ignored.
CONF_PRICE_SENSOR_ENTITY_ID = "price_sensor_entity_id"
# Opt-in: split each session's energy between grid, house battery and solar from
# the grid sensor (and the battery sensor, if any), instead of counting it all as
# grid. Off by default: it lowers the cost shown to surplus-mode users, and its
# inputs make it an estimate.
CONF_SELF_CONSUMPTION_SPLIT = "self_consumption_split"
# What a kWh drawn from the panels or the house battery is worth when the split is
# on: 0 by default, the feed-in tariff for whoever sells their surplus (charging
# the car forgoes it).
CONF_SELF_CONSUMPTION_PRICE = "self_consumption_price"
# The circuit's rating, which is not the charger's rating: a 32 A unit is often
# wired to a smaller breaker. 0 means "no override", i.e. trust the charger.
CONF_MAX_CHARGE_CURRENT_A = "max_charge_current_a"
CONF_MIN_CHARGE_CURRENT_A = "min_charge_current_a"
# A second, softer ceiling that the "Maximum current (comfort)" number entity writes
# at runtime (#137): a slower overnight charge, or room for other heavy loads. It
# narrows what the circuit rating above already allows and can never widen it. Absent
# (or 0) means no extra limit.
CONF_MAX_COMFORT_CURRENT_A = "max_comfort_current_a"
# How many phases the charger is wired on. One current setpoint applies to
# every phase, so this scales every watts<->amps conversion the surplus
# regulator and the load/inverter caps do (#41) -- a fixed choice, not a free
# integer, since 2-phase is not a residential wiring option.
CONF_INSTALLATION_PHASES = "installation_phases"
INSTALLATION_PHASE_CHOICES: tuple[str, ...] = ("1", "3")
# Total inverter output cap, for hybrid inverters whose battery hides a sudden
# household draw from the grid meter. Read against total load, not the grid.
CONF_MAX_INVERTER_POWER_W = "max_inverter_power_w"
CONF_TOTAL_LOAD_SENSOR_ENTITY_ID = "total_load_sensor_entity_id"
# With surplus mode off, aim for the highest current the protection caps allow
# instead of only ever reducing to them (#48).
CONF_CAP_ONLY_REGULATION = "cap_only_regulation"
CONF_CAP_ONLY_START_AT_MAX_CURRENT = "cap_only_start_at_max_current"
# Entities that announce a large load before the meter sees it, as
# "switch.hob: 3000, switch.oven: 2500". Bridges the sensor's latency.
CONF_LOAD_RESERVATIONS = "load_reservations"
# Optional external safety veto, e.g. an inverter's on-grid/off-grid status.
# Not prefixed `surplus_`: it applies regardless of surplus mode.
CONF_EXTERNAL_CHARGE_ALLOWED_SENSOR_ENTITY_ID = "external_charge_allowed_sensor_entity_id"
CONF_EXTERNAL_CHARGE_ALLOWED_SENSOR_INVERTED = "external_charge_allowed_sensor_inverted"
CONF_DEVICE_ID = "device_id"
# What every entity unique_id is built from. It starts as the device id and then stays put when
# Reconfigure points the entry at a replacement charger (#127).
CONF_ENTITY_IDENTITY = "entity_identity"
CONF_LOCAL_KEY = "local_key"
CONF_MAC = "mac"
CONF_PROTOCOL_VERSION = "protocol_version"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_SURPLUS_PROFILE = "surplus_profile"
CONF_SURPLUS_MODE_ENABLED = "surplus_mode_enabled"
CONF_SURPLUS_SENSOR_ENTITY_ID = "surplus_sensor_entity_id"
CONF_SURPLUS_SENSOR_INVERTED = "surplus_sensor_inverted"
CONF_SURPLUS_CURTAILMENT_SENSOR_ENTITY_ID = "surplus_curtailment_sensor_entity_id"
CONF_SURPLUS_CURTAILMENT_SENSOR_INVERTED = "surplus_curtailment_sensor_inverted"
CONF_SURPLUS_BATTERY_SOC_SENSOR_ENTITY_ID = "surplus_battery_soc_sensor_entity_id"
CONF_SURPLUS_BATTERY_SOC_HIGH_THRESHOLD_PCT = "surplus_battery_soc_high_threshold_pct"
CONF_SURPLUS_BATTERY_SOC_LOW_THRESHOLD_PCT = "surplus_battery_soc_low_threshold_pct"
CONF_SURPLUS_BATTERY_SOC_THRESHOLD_PCT = "surplus_battery_soc_threshold_pct"
CONF_SURPLUS_BATTERY_NET_DISCHARGE_SENSOR_ENTITY_ID = (
    "surplus_battery_net_discharge_sensor_entity_id"
)
CONF_SURPLUS_BATTERY_NET_DISCHARGE_SENSOR_INVERTED = "surplus_battery_net_discharge_sensor_inverted"
CONF_SURPLUS_ALLOW_BATTERY_DISCHARGE_FOR_EV = "surplus_allow_battery_discharge_for_ev"
CONF_SURPLUS_MAX_BATTERY_DISCHARGE_FOR_EV_W = "surplus_max_battery_discharge_for_ev_w"
CONF_SURPLUS_START_THRESHOLD_W = "surplus_start_threshold_w"
CONF_SURPLUS_STOP_THRESHOLD_W = "surplus_stop_threshold_w"
CONF_SURPLUS_ADJUST_UP_COOLDOWN_S = "surplus_adjust_up_cooldown_s"
CONF_SURPLUS_ADJUST_DOWN_COOLDOWN_S = "surplus_adjust_down_cooldown_s"
CONF_SURPLUS_FORECAST_SENSOR_ENTITY_ID = "surplus_forecast_sensor_entity_id"
# Pause between a surplus stop and the next surplus start, in minutes (#75).
CONF_SURPLUS_RESTART_LOCK_MIN = "surplus_restart_lock_min"
# Carry on at the minimum current instead of stopping when the surplus is too small (#75).
CONF_SURPLUS_STAY_AT_MIN_CURRENT = "surplus_stay_at_min_current"
# In surplus mode, also charge from the grid during off-peak windows (#43).
CONF_SURPLUS_CHARGE_IN_OFF_PEAK = "surplus_charge_in_off_peak"
CONF_SURPLUS_HOLD_FROM_BATTERY = "surplus_hold_from_battery"
# Stop re-sending the start command to a car that does not answer it (#105).
# Off by default: not validated on hardware yet.
CONF_STOP_RESENDING_UNANSWERED_START = "stop_resending_unanswered_start"
# Believe the session energy counter over a charger that says it is not charging
# (depow_v2 / generic_v1 after a reboot, #107). Off by default: not validated on
# hardware yet.
CONF_CHARGING_EVIDENCE_FROM_ENERGY = "charging_evidence_from_energy"
CONF_ESTIMATE_POWER_FROM_SETPOINT = "estimate_power_from_setpoint"
# A power sensor on the charger's own line (a Shelly, say): read live by the
# regulation in place of the charger's reading, which some modules serve from a
# cache that refreshes every ~10 min (#35, #118).
CONF_EV_POWER_SENSOR_ENTITY_ID = "ev_power_sensor_entity_id"
# Opt-in: while the charger's readings have not moved for this many seconds
# during a charge, the regulation takes the setpoint's power as the car's draw.
CONF_STALE_READINGS_USE_SETPOINT_S = "stale_readings_use_setpoint_s"

# Options the solar-surplus controller owns end to end: it re-reads them itself
# on a config-entry update (`SolarSurplusController.async_apply_settings`), and
# the switch / number / select entities that write them refresh themselves.
# When a config-entry update changes *only* these, the integration must NOT do
# its blanket reload -- a reload drops the charger's single local connection for
# a couple of seconds, and a `charge_session` write landing in that window is
# lost (#36). Every other option still reloads.
LIVE_APPLIABLE_OPTION_KEYS: frozenset[str] = frozenset(
    {
        CONF_SURPLUS_MODE_ENABLED,
        CONF_SURPLUS_PROFILE,
        CONF_SURPLUS_BATTERY_SOC_HIGH_THRESHOLD_PCT,
        CONF_SURPLUS_BATTERY_SOC_LOW_THRESHOLD_PCT,
        CONF_SURPLUS_BATTERY_SOC_THRESHOLD_PCT,
        CONF_SURPLUS_ALLOW_BATTERY_DISCHARGE_FOR_EV,
        CONF_SURPLUS_MAX_BATTERY_DISCHARGE_FOR_EV_W,
        CONF_SURPLUS_START_THRESHOLD_W,
        CONF_SURPLUS_STOP_THRESHOLD_W,
        CONF_SURPLUS_ADJUST_UP_COOLDOWN_S,
        CONF_SURPLUS_ADJUST_DOWN_COOLDOWN_S,
        CONF_SURPLUS_RESTART_LOCK_MIN,
        CONF_SURPLUS_STAY_AT_MIN_CURRENT,
        CONF_SURPLUS_CHARGE_IN_OFF_PEAK,
        CONF_SURPLUS_HOLD_FROM_BATTERY,
        CONF_STOP_RESENDING_UNANSWERED_START,
        CONF_EV_POWER_SENSOR_ENTITY_ID,
        CONF_STALE_READINGS_USE_SETPOINT_S,
        CONF_MAX_COMFORT_CURRENT_A,
    }
)

SERVICE_FORCE_CHARGE_FOR = "force_charge_for"
SERVICE_DRY_RUN_SURPLUS = "dry_run_surplus"
SERVICE_PAUSE_SURPLUS = "pause_surplus"
SERVICE_PROFILE_ASSISTANT = "profile_assistant"
SERVICE_SET_SURPLUS_PROFILE = "set_surplus_profile"
SERVICE_SET_VEHICLE_ENERGY = "set_vehicle_energy"
SERVICE_RELEASE_CONNECTION = "release_connection"
SERVICE_RECONNECT = "reconnect"

SURPLUS_PROFILE_ECO = "eco"
SURPLUS_PROFILE_BALANCED = "balanced"
SURPLUS_PROFILE_FAST = "fast"
# Legacy aliases kept for backward compatibility.
SURPLUS_PROFILE_AGGRESSIVE = "aggressive"
SURPLUS_PROFILE_CONSERVATIVE = "conservative"
SURPLUS_PROFILES: tuple[str, ...] = (
    SURPLUS_PROFILE_ECO,
    SURPLUS_PROFILE_BALANCED,
    SURPLUS_PROFILE_FAST,
)

CHARGER_PROFILE_DEPOW_V2 = "depow_v2"
CHARGER_PROFILE_GENERIC_V1 = "generic_v1"
# Firmwares built on Tuya's standard EV charger category (`qccdz`), with scalar
# DPs instead of the DP 102 JSON blob -- dé portable 3.5/3.7 kW on 1.1.25+ (#46).
CHARGER_PROFILE_QCCDZ_V1 = "qccdz_v1"
# Feyree portable chargers (Tuya category `qccdz`, product id ebdm8ax35pgodi2s):
# scalar per-phase DPs in the 101-125 range instead of the DP 102 blob (#98).
CHARGER_PROFILE_FEYREE_V1 = "feyree_v1"
# AFYEEV single-phase chargers (firmware 2.0.0): Tuya's standard work-state
# vocabulary on DP 3, scalar DPs in the 1-27 range, no DP 102 (#110).
CHARGER_PROFILE_AFYEEV_V1 = "afyeev_v1"
CHARGER_PROFILE_CUSTOM_JSON = "custom_json"
CHARGER_PROFILES: tuple[str, ...] = (
    CHARGER_PROFILE_CUSTOM_JSON,
    CHARGER_PROFILE_DEPOW_V2,
    CHARGER_PROFILE_GENERIC_V1,
    CHARGER_PROFILE_QCCDZ_V1,
    CHARGER_PROFILE_FEYREE_V1,
    CHARGER_PROFILE_AFYEEV_V1,
)

SURPLUS_MODE_CLASSIC = "classic"
SURPLUS_MODE_ZERO_INJECTION = "zero_injection"
SURPLUS_MODES: tuple[str, ...] = (
    SURPLUS_MODE_CLASSIC,
    SURPLUS_MODE_ZERO_INJECTION,
)

DEFAULT_NAME = "Tuya EV Charger"
DEFAULT_PROTOCOL_VERSION = "3.5"
DEFAULT_CHARGER_PROFILE = CHARGER_PROFILE_DEPOW_V2
DEFAULT_CHARGER_PROFILE_JSON = ""
SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = ("3.3", "3.4", "3.5")
DEFAULT_SCAN_INTERVAL_SECONDS = 30
# DP 107 only advertises the shortcuts the Tuya app displays, not a hardware
# constraint: chargers accept any value between their min and max in 1A steps.
# Users who own a charger that really is restricted can turn this off.
DEFAULT_CONTINUOUS_CURRENT = True
# Comma-separated vehicle names for per-car energy tracking. Empty disables it.
DEFAULT_VEHICLES = ""
# Dynamic load balancing: the most the whole house may draw from the grid, in
# watts, matching the grid sensor's unit so no line voltage has to be assumed.
# A 6 kVA French subscription is 6000. Zero disables the feature.
DEFAULT_MAX_HOUSE_POWER_W = 0
MIN_MAX_HOUSE_POWER_W = 0
MAX_MAX_HOUSE_POWER_W = 36000
# Tariff-aware charging. Windows like "22:00-06:00, 12:30-14:30"; empty means no
# tariff arbitration at all, so the feature can never block a charge for someone
# who has not configured it.
DEFAULT_OFF_PEAK_WINDOWS = ""
# Alternative source of truth for "off-peak now"; empty means windows (if any)
# decide instead. Once set, it is authoritative and windows stop gating.
DEFAULT_OFF_PEAK_SENSOR_ENTITY_ID = ""
DEFAULT_OFF_PEAK_SENSOR_INVERTED = False
# Empty means the deadline override is never suppressed -- today's pre-B10
# behaviour, unaffected until this is explicitly pointed at a sensor.
DEFAULT_CRITICAL_PEAK_SENSOR_ENTITY_ID = ""
DEFAULT_CRITICAL_PEAK_SENSOR_INVERTED = False
# Optional deadline: be at this time with this much energy delivered. Charging
# is deferred to off-peak until waiting would miss it.
DEFAULT_DEPARTURE_TIME = ""
DEFAULT_DEPARTURE_ENERGY_KWH = 0
MIN_DEPARTURE_ENERGY_KWH = 0
MAX_DEPARTURE_ENERGY_KWH = 200
# Both zero means "no prices configured", and cost is reported as unknown rather
# than as zero.
DEFAULT_OFF_PEAK_PRICE = 0.0
DEFAULT_PEAK_PRICE = 0.0
DEFAULT_PRICE_SENSOR_ENTITY_ID = ""
DEFAULT_SELF_CONSUMPTION_SPLIT = False
DEFAULT_SELF_CONSUMPTION_PRICE = 0.0
DEFAULT_MAX_CHARGE_CURRENT_A = 0
DEFAULT_MIN_CHARGE_CURRENT_A = 0
# Single-phase: what every install implicitly assumed before this option
# existed, so nobody sees a behaviour change without opting in.
DEFAULT_INSTALLATION_PHASES = "1"
DEFAULT_MAX_INVERTER_POWER_W = 0
DEFAULT_CAP_ONLY_REGULATION = False
DEFAULT_CAP_ONLY_START_AT_MAX_CURRENT = False
DEFAULT_TOTAL_LOAD_SENSOR_ENTITY_ID = ""
DEFAULT_LOAD_RESERVATIONS = ""
DEFAULT_EXTERNAL_CHARGE_ALLOWED_SENSOR_ENTITY_ID = ""
DEFAULT_EXTERNAL_CHARGE_ALLOWED_SENSOR_INVERTED = False
# The bounds of the form field, not of the applied limit: 0 disables it, and the
# ceiling is the highest current any supported charger offers.
MIN_CHARGE_CURRENT_LIMIT_A = 0
MAX_CHARGE_CURRENT_LIMIT_A = 32
MIN_SCAN_INTERVAL_SECONDS = 5
MAX_SCAN_INTERVAL_SECONDS = 300
DEFAULT_SCAN_INTERVAL = timedelta(seconds=DEFAULT_SCAN_INTERVAL_SECONDS)

# Automatic IP re-discovery. The charger's DHCP IP changes on power cycle. We
# listen for Tuya UDP broadcasts, then confirm the right device by a live read
# with our local_key. REDISCOVERY_SCAN_SECONDS is the UDP listen window;
# REDISCOVERY_COOLDOWN_SECONDS throttles how often the coordinator rescans while
# the charger stays unreachable (e.g. simply unplugged).
# A targeted scan (wantids) stops as soon as our charger is heard, so a longer
# window is nearly free when the charger is present and only matters when it is
# genuinely offline. 6s was too short: a broadcast landing outside that window
# made re-discovery miss the charger and fall through to probing neighbours.
REDISCOVERY_SCAN_SECONDS = 12
REDISCOVERY_COOLDOWN_SECONDS = 120
# Diagnosing why a poll failed costs a TCP connect and, when the port answers, a
# full status read. Without this cooldown a charger that stays broken pays that
# on every poll, forever.
FAULT_DIAGNOSIS_COOLDOWN_SECONDS = 300

# A single undecryptable poll is not enough to conclude the local_key was
# rotated: a brief session-handshake glitch on protocol 3.4/3.5 looks identical
# and clears on the next poll. Only after this many consecutive failures *and*
# the grace period below does the coordinator raise ConfigEntryAuthFailed (the
# reauth banner); before that, the poll just fails and retries. Reported in #34.
UNDECRYPTABLE_FAILURES_BEFORE_REAUTH = 3
# Counting polls is not enough (#52): at a 10 s interval three polls is 30 s,
# which another client holding the charger's single connection easily causes.
# Home Assistant stops polling a coordinator after ConfigEntryAuthFailed, so that
# short contention became a permanent outage until the key was typed in again --
# the same key, as it turned out. A rotated key never heals on its own, so
# waiting this long for the replies to become readable costs nothing.
UNDECRYPTABLE_GRACE_SECONDS = 600

# Optional Tuya Cloud assistance. Used only to fetch device credentials: at
# setup time (config flow) and to re-download the local_key when the charger is
# re-paired (which rotates the key and otherwise breaks local control). The
# cloud is never the source of telemetry — this stays a local_polling integration.
CLOUD_REGIONS: tuple[str, ...] = ("eu", "us", "cn", "in")
DEFAULT_CLOUD_REGION = "eu"
LOCAL_KEY_REFRESH_COOLDOWN_SECONDS = 900
TUYA_CONTROL_PORT = 6668
DEFAULT_SURPLUS_PROFILE = SURPLUS_PROFILE_BALANCED

DEFAULT_SURPLUS_MODE_ENABLED = False
DEFAULT_SURPLUS_SENSOR_ENTITY_ID = ""
DEFAULT_SURPLUS_SENSOR_INVERTED = False
DEFAULT_SURPLUS_CURTAILMENT_SENSOR_ENTITY_ID = ""
DEFAULT_SURPLUS_CURTAILMENT_SENSOR_INVERTED = False
DEFAULT_SURPLUS_BATTERY_SOC_SENSOR_ENTITY_ID = ""
DEFAULT_SURPLUS_BATTERY_SOC_HIGH_THRESHOLD_PCT = 95
DEFAULT_SURPLUS_BATTERY_SOC_LOW_THRESHOLD_PCT = 90
DEFAULT_SURPLUS_BATTERY_SOC_THRESHOLD_PCT = 95
DEFAULT_SURPLUS_BATTERY_NET_DISCHARGE_SENSOR_ENTITY_ID = ""
DEFAULT_SURPLUS_BATTERY_NET_DISCHARGE_SENSOR_INVERTED = False
DEFAULT_SURPLUS_ALLOW_BATTERY_DISCHARGE_FOR_EV = True
DEFAULT_SURPLUS_MAX_BATTERY_DISCHARGE_FOR_EV_W = 22000
MIN_SURPLUS_BATTERY_SOC_THRESHOLD_PCT = 0
MAX_SURPLUS_BATTERY_SOC_THRESHOLD_PCT = 100
DEFAULT_SURPLUS_START_THRESHOLD_W = 1600
DEFAULT_SURPLUS_STOP_THRESHOLD_W = 1200
# A surplus stop is followed by this pause before the next surplus start. Surplus mode
# used to stop after 60 s and restart after 30 s with nothing in between, which can
# switch the contactor every ~90 s on a day of passing clouds (#75).
DEFAULT_SURPLUS_RESTART_LOCK_MIN = 5
MIN_SURPLUS_RESTART_LOCK_MIN = 0
MAX_SURPLUS_RESTART_LOCK_MIN = 120
DEFAULT_SURPLUS_STAY_AT_MIN_CURRENT = False
DEFAULT_SURPLUS_CHARGE_IN_OFF_PEAK = False
DEFAULT_SURPLUS_HOLD_FROM_BATTERY = False
DEFAULT_STOP_RESENDING_UNANSWERED_START = False
DEFAULT_CHARGING_EVIDENCE_FROM_ENERGY = False
DEFAULT_ESTIMATE_POWER_FROM_SETPOINT = False
DEFAULT_EV_POWER_SENSOR_ENTITY_ID = ""
DEFAULT_STALE_READINGS_USE_SETPOINT_S = 0  # 0 = off
# Shorter than a minute is a charger refreshing normally, so the option starts there.
MIN_STALE_READINGS_USE_SETPOINT_S = 60
MAX_STALE_READINGS_USE_SETPOINT_S = 3600
# Readings unchanged this long during a charge are reported as stale
# (`readings_stale` on the connection health), whatever the option says.
FROZEN_READINGS_AFTER_S = 180
MIN_SURPLUS_THRESHOLD_W = 0
MAX_SURPLUS_THRESHOLD_W = 22000
MIN_SURPLUS_MAX_BATTERY_DISCHARGE_FOR_EV_W = 0
MAX_SURPLUS_MAX_BATTERY_DISCHARGE_FOR_EV_W = 22000
DEFAULT_SURPLUS_ADJUST_UP_COOLDOWN_S = 20
DEFAULT_SURPLUS_ADJUST_DOWN_COOLDOWN_S = 10
DEFAULT_SURPLUS_FORECAST_SENSOR_ENTITY_ID = ""
MIN_SURPLUS_DELAY_S = 0
MAX_SURPLUS_DELAY_S = 3600
MIN_SURPLUS_SESSION_DURATION_MIN = 0
MAX_SURPLUS_SESSION_DURATION_MIN = 1440
MIN_SURPLUS_SESSION_ENERGY_KWH = 0.0
MAX_SURPLUS_SESSION_ENERGY_KWH = 200.0
MIN_SURPLUS_END_TIME_LEN = 0
MAX_SURPLUS_END_TIME_LEN = 5

PLATFORMS: tuple[Platform, ...] = (
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.TIME,
)

ALLOWED_CURRENTS: tuple[int, ...] = (6, 8, 10, 13, 16, 20, 25, 32)

# Entities that work fine but are advanced or duplicate something friendlier, so
# a fresh install does not open on 47 entities. Created disabled; existing
# installs keep theirs and are offered a cleanup they must accept.
#   - work_state / work_state_debug: raw code and firmware string, both now
#     superseded by the translated `status` sensor
#   - adjust_current_options: the app's shortcut list, misleading now that 1A
#     steps are the default
#   - evcc_status: only meaningful when driving the charger from evcc
#   - surplus_*: valuable while tuning surplus mode, noise otherwise
ADVANCED_ENTITY_KEYS: frozenset[str] = frozenset(
    {
        "work_state",
        "work_state_debug",
        "adjust_current_options",
        "product_variant",
        "downcounter",
        "selftest",
        "evcc_status",
        "session_duration",
        "last_session_energy",
        "last_session_duration",
        "surplus_raw_w",
        "surplus_effective_w",
        "surplus_target_current_a",
        "surplus_battery_discharge_over_limit_w",
        "surplus_last_decision_reason",
        "surplus_regulation_active",
    }
)

# Marker written into the entity registry options so the integration never
# re-disables something the user has since re-enabled. Home Assistant records
# who *disabled* an entity but has no "enabled by user" flag, so we track our
# own action instead of guessing.
ENTITY_OPTION_AUTO_DISABLED = "auto_disabled"

# Numeric operating states seen on DP 101: 200 = ready to charge, 204 = paused,
# 300 = charging. Writing 200 after a session is what clears a stale power
# reading on firmwares that keep echoing the last value.
WORK_STATE_READY_TO_CHARGE = 200

DP_WORK_STATE = "101"
DP_CHARGER_INFO = "106"
DP_METRICS = "102"
DP_SCHEDULE = "151"
DP_SELFTEST = "103"
DP_ALARM = "104"
DP_CHARGE_HISTORY = "105"
DP_ADJUST_CURRENT = "107"
DP_DOWNCOUNTER = "108"
DP_WORK_STATE_DEBUG = "109"
DP_DO_CHARGE = "140"
# Known but not wired to anything. Kept because this DP map is reverse
# engineered and the numbers are hard-won -- see issue #5, where they were
# cross-checked against tuya_local. Deleting them would lose that, but nothing
# reads them, so do not assume the feature exists.
DP_DO_RESET = "141"  # unused
DP_CURRENT_TARGET = "150"
DP_MAX_CURRENT_CFG = "152"
DP_SOCKET_CFG = "154"
DP_NFC_CFG = "155"
DP_EARCH_FREE_CFG = "156"  # unused
DP_PRODUCT_VARIANT = "157"
DP_REBOOT = "142"
# tuya_local documents 188 as a "Refresh" button, not a charge-active flag, and
# it measured false here while the charger was actively WORKING -- which is why
# the original device report in #5 mapped it wrongly.
DP_HEARTBEAT = "188"  # unused
DP_NUM = "189"

# Tuya standard EV charger category (`qccdz`) layout, from the device's Thing Model
# (Tuya IoT "Query Things Data Model") and cross-checked against real dumps in #46.
# Scales are the Thing Model's: 48/49/50 in tenths, 25 in hundredths.
QCCDZ_DP_CURRENT_TARGET = "4"  # charge_cur_set, 1-16 A
QCCDZ_DP_FAULT = "10"  # fault bitmap, labels below
QCCDZ_DP_CONNECTION_STATE = "13"  # controlpi_* pilot state
QCCDZ_DP_SWITCH = "18"  # switch: does not stop a session in progress
QCCDZ_DP_SYSTEM_VERSION = "23"
QCCDZ_DP_TEMPERATURE = "24"  # degrees C
QCCDZ_DP_SESSION_ENERGY = "25"  # charge_energy_once, 0.01 kWh
QCCDZ_DP_CHARGE_DISCHARGE = "35"  # charge / discharge / disabled: the app's start/stop
QCCDZ_DP_AUTO_START = "36"  # auto_start_enabled: start charging as soon as the car is plugged in
QCCDZ_DP_EVSE_STATE = "38"
QCCDZ_DP_SESSION_START = "54"  # charge_start_moment, Unix timestamp as a string
QCCDZ_DP_POWER = "48"  # charge_power, 0.1 kW
QCCDZ_DP_CURRENT = "49"  # charge_current, 0.1 A
QCCDZ_DP_VOLTAGE = "50"  # charge_voltage, 0.1 V
# Upper bound of charge_cur_set in the Thing Model; there is no DP 152 equivalent.
# The default only: a non-zero `max_charge_current_a` replaces it, which is how a
# 32 A unit on this layout gets past 16 A.
QCCDZ_MAX_CURRENT_A = 16
QCCDZ_FAULT_LABELS: tuple[str, ...] = (
    "ov_cr",
    "ov2_cr_fault",
    "ov_vol",
    "undervoltage_alarm",
    "contactor_adhesion",
    "contactor_fault",
    "earth_fault",
    "meter_hardware_alarm",
    "scram_fault",
    "cp_fault",
    "meter_commu_fault",
    "card_reader_fault",
    "cir_short_fault",
    "adhesion_fault",
    "self_test_alarm",
    "leakagecurr_alarm",
    "high_temp",
)

# Feyree portable EV chargers (11/22 kW, Tuya product id ebdm8ax35pgodi2s), from a
# real dump in #98 cross-checked against make-all/tuya-local's feyree config.
# Voltages and currents are in tenths, power in tenths of a kW, energy in tenths
# of a kWh, temperature in tenths of a degree.
FEYREE_DP_FAULT = "10"  # fault bitmap, same layout as the qccdz DP 10
FEYREE_DP_STATUS = "101"  # enum string: "charing", "no_connet", "connect", ...
FEYREE_DP_VOLTAGE_L1 = "102"  # 0.1 V (whole volts on the Kolanky variant, #136)
FEYREE_DP_VOLTAGE_L2 = "103"
FEYREE_DP_VOLTAGE_L3 = "104"
FEYREE_DP_CURRENT_L1 = "105"  # 0.1 A
FEYREE_DP_CURRENT_L2 = "106"
FEYREE_DP_CURRENT_L3 = "107"
FEYREE_DP_POWER_TOTAL = (
    "109"  # 0.1 kW, quantised -- phases are derived, unless fewer than three report
)
FEYREE_DP_TEMPERATURE = "110"  # 0.1 °C
FEYREE_DP_SESSION_ENERGY = "112"  # 0.1 kWh
FEYREE_DP_MAX_CURRENT_CFG = "113"  # string like "Max16A"
FEYREE_DP_CURRENT_TARGET = "114"  # A
FEYREE_DP_DO_CHARGE = "124"  # enum: OpenCharging / CloseCharging / WaitOperation

# AFYEEV single-phase charger, firmware 2.0.0, from the capture taken while charging
# in #110. Power is a whole number of kW (3 at 16 A, about 3.7 kW; 2 at 10 A),
# DP 5 carries the same figure. No voltage and no current are reported. The
# session energy (DP 25) and the lifetime energy (DP 1), both in 0.01 kWh, only
# move when a session ends.
AFYEEV_DP_ENERGY_TOTAL = "1"  # 0.01 kWh, never resets
AFYEEV_DP_STATUS = "3"  # Tuya work_state: charger_free / charger_charging / ...
AFYEEV_DP_CURRENT_TARGET = "4"  # A
AFYEEV_DP_POWER = "9"  # whole kW
AFYEEV_DP_FAULT = "10"  # fault bitmap, read with the qccdz labels
AFYEEV_DP_DO_CHARGE = "18"  # bool: on starts, off stops
AFYEEV_DP_FIRMWARE = "23"
AFYEEV_DP_TEMPERATURE = "24"  # degrees C
AFYEEV_DP_SESSION_ENERGY = "25"  # 0.01 kWh, of the session that just ended
