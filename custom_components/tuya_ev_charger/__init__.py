from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import format_mac
from homeassistant.helpers.storage import Store

if TYPE_CHECKING:
    from homeassistant.helpers.typing import ConfigType

from . import controller_state
from .cloud import async_thing_model_report, has_cloud_credentials
from .const import (
    ADVANCED_ENTITY_KEYS,
    CHARGER_PROFILES,
    CONF_CHARGER_PROFILE,
    CONF_CHARGER_PROFILE_JSON,
    CONF_CHARGING_EVIDENCE_FROM_ENERGY,
    CONF_DEVICE_ID,
    CONF_ENTITY_IDENTITY,
    CONF_LOCAL_KEY,
    CONF_MAC,
    CONF_MAX_CHARGE_CURRENT_A,
    CONF_PROTOCOL_VERSION,
    CONF_SCAN_INTERVAL,
    CONF_VEHICLES,
    CONFIG_ENTRY_VERSION,
    DEFAULT_CHARGER_PROFILE,
    DEFAULT_CHARGER_PROFILE_JSON,
    DEFAULT_CHARGING_EVIDENCE_FROM_ENERGY,
    DEFAULT_SCAN_INTERVAL_SECONDS,
    DOMAIN,
    LIVE_APPLIABLE_OPTION_KEYS,
    MAX_SCAN_INTERVAL_SECONDS,
    MIN_SCAN_INTERVAL_SECONDS,
    PLATFORMS,
    SERVICE_DRY_RUN_SURPLUS,
    SERVICE_FORCE_CHARGE_FOR,
    SERVICE_PAUSE_SURPLUS,
    SERVICE_PROFILE_ASSISTANT,
    SERVICE_RECONNECT,
    SERVICE_RELEASE_CONNECTION,
    SERVICE_SET_SURPLUS_PROFILE,
    SERVICE_SET_VEHICLE_ENERGY,
)
from .coordinator import TuyaEVChargerDataUpdateCoordinator
from .entity_cleanup import (
    async_disable_entities,
    is_already_handled,
    missing_dp_entity_keys,
    unavailable_capability_keys,
)
from .errors import validation_error
from .option_values import option_bool
from .repairs import (
    ISSUE_TIDY_ENTITIES,
    async_clear,
    async_offer_entity_cleanup,
    async_sync_config_problems,
)
from .session_costing import SessionMeter
from .session_history import SessionHistory
from .solar_surplus import SolarSurplusController
from .surplus_profiles import (
    apply_surplus_profile,
    is_supported_surplus_profile,
    normalize_surplus_profile,
)
from .tuya_ev_charger import TuyaEVChargerClient
from .vehicle_curves import VehicleChargeCurves
from .vehicles import VehicleEnergyTracker, configured_vehicles
from .wake import async_wake_charger

LOGGER = logging.getLogger(__name__)

# How long the setup waits for the charger's first answer before it goes on without it (#163).
FIRST_READ_BUDGET_S = 5.0

SERVICE_DATA_ENTRY_ID = "entry_id"
SERVICE_DATA_DURATION_MINUTES = "duration_minutes"
SERVICE_DATA_CURRENT_A = "current_a"
SERVICE_DATA_APPLY = "apply"
SERVICE_DATA_PROFILE = "profile"
SERVICE_DATA_VEHICLE = "vehicle"
SERVICE_DATA_ENERGY_KWH = "energy_kwh"

SERVICE_FORCE_CHARGE_SCHEMA = vol.Schema(
    {
        vol.Optional(SERVICE_DATA_ENTRY_ID): str,
        vol.Required(SERVICE_DATA_DURATION_MINUTES): vol.All(
            vol.Coerce(int),
            vol.Range(min=0, max=24 * 60),
        ),
        vol.Optional(SERVICE_DATA_CURRENT_A): vol.All(
            vol.Coerce(int),
            vol.Range(min=6, max=32),
        ),
    }
)
SERVICE_PAUSE_SURPLUS_SCHEMA = vol.Schema(
    {
        vol.Optional(SERVICE_DATA_ENTRY_ID): str,
        vol.Required(SERVICE_DATA_DURATION_MINUTES): vol.All(
            vol.Coerce(int),
            vol.Range(min=0, max=24 * 60),
        ),
    }
)
SERVICE_PROFILE_ASSISTANT_SCHEMA = vol.Schema(
    {
        vol.Optional(SERVICE_DATA_ENTRY_ID): str,
        vol.Optional(SERVICE_DATA_APPLY, default=False): bool,
    }
)
SERVICE_SET_SURPLUS_PROFILE_SCHEMA = vol.Schema(
    {
        vol.Optional(SERVICE_DATA_ENTRY_ID): str,
        vol.Required(SERVICE_DATA_PROFILE): vol.All(str, vol.Length(min=1)),
    }
)

SERVICE_RECONNECT_SCHEMA = vol.Schema({vol.Optional(SERVICE_DATA_ENTRY_ID): str})
SERVICE_RELEASE_CONNECTION_SCHEMA = vol.Schema(
    {
        vol.Optional(SERVICE_DATA_ENTRY_ID): str,
        vol.Required(SERVICE_DATA_DURATION_MINUTES): vol.All(
            vol.Coerce(int),
            vol.Range(min=0, max=120),
        ),
    }
)

SERVICE_DRY_RUN_SURPLUS_SCHEMA = vol.Schema(
    {
        vol.Optional(SERVICE_DATA_ENTRY_ID): str,
    }
)

SERVICE_SET_VEHICLE_ENERGY_SCHEMA = vol.Schema(
    {
        vol.Optional(SERVICE_DATA_ENTRY_ID): str,
        vol.Required(SERVICE_DATA_VEHICLE): vol.All(str, vol.Length(min=1)),
        vol.Required(SERVICE_DATA_ENERGY_KWH): vol.All(
            vol.Coerce(float),
            vol.Range(min=0),
        ),
    }
)


@dataclass(slots=True)
class TuyaEVChargerRuntimeData:
    client: TuyaEVChargerClient
    coordinator: TuyaEVChargerDataUpdateCoordinator
    # What every entity unique_id and the device identifier are built from. It is the
    # config entry's saved identity, which starts as the charger's device id and then stays
    # put when Reconfigure points the entry at a replacement charger (#127).
    identity: str
    solar_surplus_controller: SolarSurplusController | None = None
    vehicle_tracker: VehicleEnergyTracker | None = None
    session_history: SessionHistory | None = None
    vehicle_curves: VehicleChargeCurves | None = None
    # The options as they were when this entry was set up, so the update
    # listener can tell an in-place-appliable surplus change from one that
    # needs a full reload. Refreshed whenever a change is applied in place.
    options_snapshot: dict[str, Any] | None = None


def _scan_interval_seconds(entry: ConfigEntry) -> int:
    try:
        configured_value = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL_SECONDS))
    except (TypeError, ValueError):
        configured_value = DEFAULT_SCAN_INTERVAL_SECONDS
    return max(MIN_SCAN_INTERVAL_SECONDS, min(MAX_SCAN_INTERVAL_SECONDS, configured_value))


def _charger_profile(entry: ConfigEntry) -> str:
    configured_value = entry.options.get(
        CONF_CHARGER_PROFILE,
        entry.data.get(CONF_CHARGER_PROFILE, DEFAULT_CHARGER_PROFILE),
    )
    normalized = str(configured_value).strip().lower()
    if normalized in CHARGER_PROFILES:
        return normalized
    return DEFAULT_CHARGER_PROFILE


def _charger_profile_json(entry: ConfigEntry) -> str:
    configured_value = entry.options.get(
        CONF_CHARGER_PROFILE_JSON,
        entry.data.get(CONF_CHARGER_PROFILE_JSON, DEFAULT_CHARGER_PROFILE_JSON),
    )
    return str(configured_value or "").strip()


def _max_charge_current_a(entry: ConfigEntry) -> int:
    """The user's current ceiling, 0 when unset or unparseable (no limit)."""
    try:
        return max(0, int(entry.options.get(CONF_MAX_CHARGE_CURRENT_A, 0)))
    except (TypeError, ValueError):
        return 0


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Bring an older config entry up to the current schema.

    Nothing needs migrating yet -- every release so far has added *options*,
    which carry their own defaults, and has never changed the shape of
    `entry.data`. The hook exists anyway so that the first change which does need
    one has somewhere to go: without it, Home Assistant refuses to load an entry
    whose version it does not recognise, and the user sees a broken integration
    with no route back.

    Returning False on a *newer* version is deliberate. That happens when someone
    downgrades the integration, and silently loading an entry written by a later
    release risks misreading fields it does not know about.
    """
    if entry.version > CONFIG_ENTRY_VERSION:
        LOGGER.error(
            "Config entry for %s was written by a newer version of the integration "
            "(entry v%s > supported v%s); downgrade is not supported.",
            entry.title,
            entry.version,
            CONFIG_ENTRY_VERSION,
        )
        return False

    # Future migrations chain from here, oldest first:
    #     if entry.version == 1: ... hass.config_entries.async_update_entry(...)
    return True


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services once, whether or not an entry is loaded yet.

    Registering them from ``async_setup_entry`` meant they vanished with the last
    entry and did not exist at all until one was configured. Each handler resolves
    its target entry and raises a clear error when none is loaded.
    """
    _register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    client = TuyaEVChargerClient(
        device_id=entry.data[CONF_DEVICE_ID],
        host=entry.data[CONF_HOST],
        local_key=entry.data[CONF_LOCAL_KEY],
        protocol_version=entry.data[CONF_PROTOCOL_VERSION],
        charger_profile=_charger_profile(entry),
        charger_profile_json=_charger_profile_json(entry),
        max_current_a=_max_charge_current_a(entry),
        charging_evidence=option_bool(
            entry.options,
            CONF_CHARGING_EVIDENCE_FROM_ENERGY,
            DEFAULT_CHARGING_EVIDENCE_FROM_ENERGY,
        ),
    )

    try:
        await client.async_connect()
    except (OSError, ValueError, RuntimeError) as err:
        raise ConfigEntryNotReady(
            f"Unable to initialize charger client for {entry.title}: {err}"
        ) from err

    coordinator = TuyaEVChargerDataUpdateCoordinator(
        hass=hass,
        client=client,
        entry=entry,
        update_interval=timedelta(seconds=_scan_interval_seconds(entry)),
    )

    # The coordinator relocates the charger by device_id if its DHCP IP changed,
    # so the first refresh can succeed even from a stale host.
    #
    # A charger that does not answer does NOT keep the entry from loading: raising
    # ConfigEntryNotReady would leave the retry to Home Assistant, which spaces its
    # attempts out to 10 minutes, long after a charger switched off at the wall has
    # powered back up (#143). The entry loads with every entity unavailable instead,
    # and the coordinator asks again on its own, every 30 to 120 s. Only a refused key
    # is passed on, because that one needs the user.
    #
    # Nor does it hold Home Assistant's startup for the whole recovery: a charger that
    # is off costs a failed read, a network scan and a second read, 18 s in all (#163).
    # The setup waits FIRST_READ_BUDGET_S for the answer, which an answering charger
    # gives in about a second, then goes on while the refresh finishes behind it.
    refresh = entry.async_create_background_task(
        hass, coordinator.async_refresh(), name=f"{DOMAIN}_first_refresh"
    )
    done, _pending = await asyncio.wait({refresh}, timeout=FIRST_READ_BUDGET_S)
    if done:
        refresh.result()
        if isinstance(coordinator.last_exception, ConfigEntryAuthFailed):
            raise coordinator.last_exception
        if not coordinator.last_update_success:
            _warn_charger_silent(entry, client, coordinator)
    else:
        LOGGER.debug(
            "The charger of %s has not answered after %s s: the setup goes on without it.",
            entry.title,
            FIRST_READ_BUDGET_S,
        )

    # Persist any relocated IP and learn the MAC (used by DHCP auto-discovery).
    # Done before the update listener is registered so it does not trigger a reload.
    await _async_reconcile_network_info(hass, entry, coordinator)
    if not done:
        entry.async_create_background_task(
            hass,
            _async_finish_first_read(hass, entry, client, coordinator, refresh),
            name=f"{DOMAIN}_first_refresh_follow_up",
        )

    runtime_data = TuyaEVChargerRuntimeData(
        client=client,
        coordinator=coordinator,
        identity=_pin_identity(hass, entry),
        options_snapshot=dict(entry.options),
    )

    vehicle_tracker = VehicleEnergyTracker(hass, entry.entry_id)
    await vehicle_tracker.async_load()
    await vehicle_tracker.async_ensure_active(configured_vehicles(entry.options.get(CONF_VEHICLES)))
    runtime_data.vehicle_tracker = vehicle_tracker
    coordinator.vehicle_tracker = vehicle_tracker

    session_history = SessionHistory(hass, entry.entry_id)
    await session_history.async_load()
    runtime_data.session_history = session_history
    coordinator.session_history = session_history

    coordinator.session_meter_store = Store(
        hass, 1, f"tuya_ev_charger_session_meter_{entry.entry_id}"
    )
    coordinator.session_meter = SessionMeter.from_stored(
        await coordinator.session_meter_store.async_load()
    )

    vehicle_curves = VehicleChargeCurves(hass, entry.entry_id)
    await vehicle_curves.async_load()
    runtime_data.vehicle_curves = vehicle_curves
    coordinator.vehicle_curves = vehicle_curves

    runtime_data.solar_surplus_controller = SolarSurplusController(
        hass=hass,
        entry=entry,
        client=client,
        coordinator=coordinator,
        store=Store(
            hass,
            controller_state.STORAGE_VERSION,
            f"tuya_ev_charger_controller_{entry.entry_id}",
        ),
    )
    coordinator.solar_surplus_controller = runtime_data.solar_surplus_controller
    await runtime_data.solar_surplus_controller.async_restore()
    await runtime_data.solar_surplus_controller.async_start()
    entry.runtime_data = runtime_data
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await _async_tidy_entities(hass, entry, coordinator)
    if coordinator.data is None:
        # Which capabilities the charger lacks is read off its first answer.
        _async_tidy_on_first_read(entry, coordinator)
    # Settings that are switched on but cannot work. Re-checked on every reload,
    # so fixing one clears its notice without needing a restart.
    if runtime_data.solar_surplus_controller is not None:
        async_sync_config_problems(
            hass, entry.entry_id, runtime_data.solar_surplus_controller.config_problems()
        )
    LOGGER.debug("Tuya EV charger integration initialized: %s", entry.title)
    return True


def _warn_charger_silent(
    entry: ConfigEntry,
    client: TuyaEVChargerClient,
    coordinator: TuyaEVChargerDataUpdateCoordinator,
) -> None:
    LOGGER.warning(
        "The charger of %s does not answer at %s: its entities are unavailable "
        "until it does, and it is asked again every %s s.",
        entry.title,
        client.host,
        int(coordinator.update_interval.total_seconds()) if coordinator.update_interval else 0,
    )


async def _async_finish_first_read(
    hass: HomeAssistant,
    entry: ConfigEntry,
    client: TuyaEVChargerClient,
    coordinator: TuyaEVChargerDataUpdateCoordinator,
    refresh: asyncio.Future[None],
) -> None:
    """What the setup does with the first answer when it did not wait for it.

    A refused key needs no handling here: the coordinator starts the reauthentication
    itself when it is not told to raise. A host, key or MAC learned meanwhile is saved,
    which reloads the entry once, on the address it already talks to.
    """
    await refresh
    if isinstance(coordinator.last_exception, ConfigEntryAuthFailed):
        return
    if not coordinator.last_update_success:
        _warn_charger_silent(entry, client, coordinator)
    await _async_reconcile_network_info(hass, entry, coordinator)


def _async_tidy_on_first_read(
    entry: ConfigEntry,
    coordinator: TuyaEVChargerDataUpdateCoordinator,
) -> None:
    """Run the entity tidy-up once the first reading arrives, for a charger set up while off."""
    remove: Callable[[], None] | None = None

    @callback
    def _on_update() -> None:
        nonlocal remove
        if remove is None or coordinator.data is None:
            return
        remove()
        remove = None
        entry.async_create_background_task(
            coordinator.hass,
            _async_tidy_entities(coordinator.hass, entry, coordinator),
            name=f"{DOMAIN}_tidy_on_first_read",
        )

    remove = coordinator.async_add_listener(_on_update)

    @callback
    def _stop() -> None:
        nonlocal remove
        if remove is not None:
            remove()
            remove = None

    entry.async_on_unload(_stop)


async def _async_tidy_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: TuyaEVChargerDataUpdateCoordinator,
) -> None:
    """Keep an existing install's entity list close to a fresh one.

    `entity_registry_enabled_default` only applies at first registration, so it
    does nothing for entities already in the registry. Capabilities this charger
    physically lacks are disabled outright — they could never hold a value.
    Advanced-but-working entities are only *offered*, because Home Assistant
    cannot tell one the user deliberately kept from one merely enabled by
    default.
    """
    await async_disable_entities(
        hass,
        entry.entry_id,
        unavailable_capability_keys(coordinator.data)
        | missing_dp_entity_keys(coordinator.client.has_dp),
        reason="this charger does not expose",
    )

    registry = er.async_get(hass)
    pending = len(
        [
            candidate
            for candidate in er.async_entries_for_config_entry(registry, entry.entry_id)
            if candidate.disabled_by is None
            and any(candidate.unique_id.endswith(f"_{key}") for key in ADVANCED_ENTITY_KEYS)
            and not is_already_handled(candidate)
        ]
    )
    if pending:
        async_offer_entity_cleanup(hass, entry.entry_id, pending)
    else:
        async_clear(hass, entry.entry_id, ISSUE_TIDY_ENTITIES)


async def _async_reconcile_network_info(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: TuyaEVChargerDataUpdateCoordinator,
) -> None:
    """Sync the config entry with the charger's real network identity.

    Persists a host relocated in-memory by the coordinator and, when a relocation
    scan happened, records the MAC so Home Assistant DHCP discovery can auto-update
    the IP later. Uses only data the coordinator already gathered (no extra scan),
    and must run before the update listener is registered to avoid an entry reload.
    """
    updates: dict[str, str] = {}

    live_host = coordinator.client.host
    if live_host and live_host != entry.data.get(CONF_HOST):
        updates[CONF_HOST] = live_host

    # A local_key refreshed from the cloud (charger re-paired) must be persisted,
    # otherwise every restart would start from the stale key again.
    if coordinator.new_local_key and coordinator.new_local_key != entry.data.get(CONF_LOCAL_KEY):
        updates[CONF_LOCAL_KEY] = coordinator.new_local_key

    if not _normalized_mac(entry.data.get(CONF_MAC)) and coordinator.last_discovery:
        mac = _normalized_mac(coordinator.last_discovery.get("mac"))
        if mac:
            updates[CONF_MAC] = mac

    if updates:
        hass.config_entries.async_update_entry(entry, data={**entry.data, **updates})


def _pin_identity(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """The identity the entities are keyed on, saved on the entry the first time it is read.

    Until now every unique_id was built from the device id in the entry, so that is the
    identity an existing entry starts with: nothing is renamed, including on an entry that was
    pointed at another charger by an older Reconfigure. Once saved, a later Reconfigure to a
    replacement charger changes the device id the client talks to and leaves this alone.
    """
    identity = str(entry.data.get(CONF_ENTITY_IDENTITY) or "").strip()
    if identity:
        return identity
    identity = str(entry.data[CONF_DEVICE_ID])
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_ENTITY_IDENTITY: identity}
    )
    return identity


def _normalized_mac(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text or ":" not in text:
        return None
    return format_mac(text)


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """React to a config-entry update.

    A full reload drops the charger's single local connection for a couple of
    seconds, long enough to lose a `charge_session` write that lands in the gap
    (#36). When the only thing that changed is a surplus runtime knob the
    controller can re-read on its own, apply it in place instead of reloading.
    """
    runtime_data = getattr(entry, "runtime_data", None)
    if isinstance(runtime_data, TuyaEVChargerRuntimeData):
        controller = runtime_data.solar_surplus_controller
        previous = runtime_data.options_snapshot
    else:
        controller = previous = None

    if runtime_data is not None and controller is not None and previous is not None:
        current = dict(entry.options)
        changed = {
            key for key in previous.keys() | current.keys() if previous.get(key) != current.get(key)
        }
        if changed and changed <= LIVE_APPLIABLE_OPTION_KEYS:
            runtime_data.options_snapshot = current
            await controller.async_apply_settings()
            async_sync_config_problems(hass, entry.entry_id, controller.config_problems())
            runtime_data.coordinator.async_update_listeners()
            LOGGER.debug(
                "Applied %s in place for %s; no reload needed", sorted(changed), entry.title
            )
            return

    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    runtime_data: TuyaEVChargerRuntimeData | None = entry.runtime_data
    if runtime_data is not None and runtime_data.solar_surplus_controller is not None:
        await runtime_data.solar_surplus_controller.async_shutdown()
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    # Release the charger's single local connection so a reload/restart does not
    # leave a zombie socket that makes the device refuse the next connection.
    if runtime_data is not None:
        if runtime_data.vehicle_curves is not None:
            import time

            await runtime_data.vehicle_curves.async_flush(time.monotonic(), force=True)
        await runtime_data.client.async_close()
    return unloaded


@callback
def _register_services(hass: HomeAssistant) -> None:
    async def _handle_force_charge(call: ServiceCall) -> None:
        entry = _resolve_entry_from_call(hass, call)
        controller = _resolve_controller(entry)
        duration_minutes = int(call.data[SERVICE_DATA_DURATION_MINUTES])
        current_a = call.data.get(SERVICE_DATA_CURRENT_A)
        await controller.async_force_charge_for(
            duration_s=duration_minutes * 60,
            current_a=int(current_a) if current_a is not None else None,
        )

    async def _handle_pause_surplus(call: ServiceCall) -> None:
        entry = _resolve_entry_from_call(hass, call)
        controller = _resolve_controller(entry)
        duration_minutes = int(call.data[SERVICE_DATA_DURATION_MINUTES])
        await controller.async_pause_for(duration_s=duration_minutes * 60)

    async def _handle_profile_assistant(call: ServiceCall) -> None:
        entry = _resolve_entry_from_call(hass, call)
        controller = _resolve_controller(entry)
        apply_suggestion = bool(call.data.get(SERVICE_DATA_APPLY, False))

        report = await controller.async_profile_assistant_report()
        if has_cloud_credentials(entry):
            thing_model = await async_thing_model_report(
                hass, entry, await entry.runtime_data.client.async_get_raw_dps()
            )
            if thing_model is not None:
                report["thing_model"] = thing_model
        suggested = str(report.get("suggested_profile", "")).lower()
        applied_profile: str | None = None
        if apply_suggestion and suggested in CHARGER_PROFILES:
            new_options = dict(entry.options)
            new_options[CONF_CHARGER_PROFILE] = suggested
            hass.config_entries.async_update_entry(entry, options=new_options)
            applied_profile = suggested

        payload = {
            "entry_id": entry.entry_id,
            "entry_title": entry.title,
            "suggested_profile": suggested or None,
            "applied_profile": applied_profile,
            "report": report,
        }
        hass.bus.async_fire(f"{DOMAIN}_profile_assistant", payload)
        persistent_notification.async_create(
            hass=hass,
            title=f"Tuya EV Charger Profile Assistant ({entry.title})",
            message=(
                "Profile assistant report:\n\n```json\n"
                f"{json.dumps(payload, indent=2, ensure_ascii=True)}\n```"
            ),
            notification_id=f"{DOMAIN}_{entry.entry_id}_profile_assistant",
        )

    async def _handle_set_surplus_profile(call: ServiceCall) -> None:
        entry = _resolve_entry_from_call(hass, call)
        raw_profile = call.data[SERVICE_DATA_PROFILE]
        if not is_supported_surplus_profile(raw_profile):
            raise validation_error("unsupported_surplus_profile", profile=raw_profile)
        normalized_profile = normalize_surplus_profile(raw_profile)
        new_options = apply_surplus_profile(dict(entry.options), normalized_profile)
        hass.config_entries.async_update_entry(entry, options=new_options)

    hass.services.async_register(
        DOMAIN,
        SERVICE_FORCE_CHARGE_FOR,
        _handle_force_charge,
        schema=SERVICE_FORCE_CHARGE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_PAUSE_SURPLUS,
        _handle_pause_surplus,
        schema=SERVICE_PAUSE_SURPLUS_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_PROFILE_ASSISTANT,
        _handle_profile_assistant,
        schema=SERVICE_PROFILE_ASSISTANT_SCHEMA,
    )

    async def _handle_set_vehicle_energy(call: ServiceCall) -> None:
        entry = _resolve_entry_from_call(hass, call)
        tracker = _resolve_vehicle_tracker(entry)
        vehicle = str(call.data[SERVICE_DATA_VEHICLE]).strip()
        known = configured_vehicles(entry.options.get(CONF_VEHICLES))
        if vehicle not in known:
            raise validation_error(
                "unknown_vehicle_configured",
                vehicle=vehicle,
                configured=", ".join(known) if known else "(none)",
            )
        await tracker.async_set_total(vehicle, float(call.data[SERVICE_DATA_ENERGY_KWH]))
        runtime_data: TuyaEVChargerRuntimeData = entry.runtime_data
        # The per-vehicle sensors read from the tracker, so they need a nudge —
        # but not a poll: the charger has a single local connection, and nothing
        # about a manual correction requires reading the device.
        runtime_data.coordinator.async_update_listeners()

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_SURPLUS_PROFILE,
        _handle_set_surplus_profile,
        schema=SERVICE_SET_SURPLUS_PROFILE_SCHEMA,
    )

    async def _handle_dry_run_surplus(call: ServiceCall) -> None:
        entry = _resolve_entry_from_call(hass, call)
        controller = _resolve_controller(entry)
        report = controller.async_dry_run()
        payload = {"entry_id": entry.entry_id, "entry_title": entry.title, **report}
        hass.bus.async_fire(f"{DOMAIN}_dry_run_surplus", payload)
        persistent_notification.async_create(
            hass=hass,
            title=f"Tuya EV Charger surplus dry run ({entry.title})",
            message=(
                "What surplus regulation would do right now, with nothing written "
                "to the charger:\n\n```json\n"
                f"{json.dumps(payload, indent=2, ensure_ascii=True)}\n```"
            ),
            notification_id=f"{DOMAIN}_{entry.entry_id}_dry_run_surplus",
        )

    async def _handle_reconnect(call: ServiceCall) -> None:
        # Unlike the other services this one has to reach an entry that is not loaded:
        # a charger that is off leaves its entry waiting for a retry, and that is the
        # entry to wake.
        entry = _resolve_any_entry_from_call(hass, call)
        result = async_wake_charger(hass, entry)
        LOGGER.debug("Reconnect requested for %s: %s", entry.title, result)

    async def _handle_release_connection(call: ServiceCall) -> None:
        entry = _resolve_entry_from_call(hass, call)
        runtime_data: TuyaEVChargerRuntimeData = entry.runtime_data
        minutes = int(call.data[SERVICE_DATA_DURATION_MINUTES])
        if minutes <= 0:
            runtime_data.coordinator.async_resume_connection()
            return
        await runtime_data.coordinator.async_release_connection(duration_s=minutes * 60)

    hass.services.async_register(
        DOMAIN,
        SERVICE_RECONNECT,
        _handle_reconnect,
        schema=SERVICE_RECONNECT_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RELEASE_CONNECTION,
        _handle_release_connection,
        schema=SERVICE_RELEASE_CONNECTION_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DRY_RUN_SURPLUS,
        _handle_dry_run_surplus,
        schema=SERVICE_DRY_RUN_SURPLUS_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_VEHICLE_ENERGY,
        _handle_set_vehicle_energy,
        schema=SERVICE_SET_VEHICLE_ENERGY_SCHEMA,
    )


def _resolve_any_entry_from_call(hass: HomeAssistant, call: ServiceCall) -> ConfigEntry:
    """The entry a call names, loaded or not (a waiting entry has no runtime data)."""
    entry_id = str(call.data.get(SERVICE_DATA_ENTRY_ID, "")).strip()
    entries = hass.config_entries.async_entries(DOMAIN)
    if entry_id:
        for entry in entries:
            if entry.entry_id == entry_id:
                return entry
        raise validation_error("entry_not_found", entry_id=entry_id)
    if len(entries) == 1:
        return entries[0]
    if not entries:
        raise validation_error("no_entries")
    raise validation_error("multiple_entries", field=SERVICE_DATA_ENTRY_ID)


def _resolve_entry_from_call(hass: HomeAssistant, call: ServiceCall) -> ConfigEntry:
    entry_id = str(call.data.get(SERVICE_DATA_ENTRY_ID, "")).strip()
    entries = hass.config_entries.async_entries(DOMAIN)
    loaded_entries = [
        entry for entry in entries if getattr(entry, "runtime_data", None) is not None
    ]
    if entry_id:
        for entry in loaded_entries:
            if entry.entry_id == entry_id:
                return entry
        raise validation_error("entry_not_loaded", entry_id=entry_id)
    if len(loaded_entries) == 1:
        return loaded_entries[0]
    if not loaded_entries:
        raise validation_error("no_loaded_entries")
    raise validation_error("multiple_entries", field=SERVICE_DATA_ENTRY_ID)


def _resolve_vehicle_tracker(entry: ConfigEntry) -> VehicleEnergyTracker:
    runtime_data: TuyaEVChargerRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime_data is None or runtime_data.vehicle_tracker is None:
        raise validation_error("vehicle_tracking_disabled", entry_id=entry.entry_id)
    return runtime_data.vehicle_tracker


def _resolve_controller(entry: ConfigEntry) -> SolarSurplusController:
    runtime_data: TuyaEVChargerRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime_data is None or runtime_data.solar_surplus_controller is None:
        raise validation_error("surplus_controller_unavailable_entry", entry_id=entry.entry_id)
    return runtime_data.solar_surplus_controller
