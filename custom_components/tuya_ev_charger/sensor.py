from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from . import TuyaEVChargerRuntimeData
from .charge_gates import DecisionReason
from .charger_metrics import EVCC_STATUS_OPTIONS, STATUS_OPTIONS, EVMetrics, evcc_status
from .const import (
    ADVANCED_ENTITY_KEYS,
    CARD_ROLE_ALARM,
    CARD_ROLE_CURRENT,
    CARD_ROLE_INDEX,
    CARD_ROLE_LAST_DECISION,
    CARD_ROLE_POWER,
    CARD_ROLE_SELFTEST,
    CARD_ROLE_SURPLUS_DISCHARGE_OVER_LIMIT,
    CARD_ROLE_SURPLUS_EFFECTIVE,
    CARD_ROLE_SURPLUS_RAW,
    CARD_ROLE_SURPLUS_TARGET_CURRENT,
    CARD_ROLE_TEMPERATURE,
    CARD_ROLE_VOLTAGE,
    CARD_ROLE_WORK_STATE,
    CONF_VEHICLES,
    DEFAULT_VEHICLES,
)
from .depow_codes import alarm_code, alarm_reason
from .entity import TuyaEVChargerEntity
from .solar_surplus import SolarSurplusSnapshot
from .vehicles import configured_vehicles

PARALLEL_UPDATES = 0  # Read-only: values come from the shared coordinator, so nothing to serialise.


@dataclass(frozen=True, kw_only=True)
class TuyaEVChargerSensorDescription(SensorEntityDescription):
    value_fn: Callable[[EVMetrics], float | int | str | None]


def _phase_attr(phase: str, attribute: str) -> Callable[[EVMetrics], float | None]:
    """Read one phase reading, or None when the model does not wire that phase.

    Single-phase chargers report L2/L3 as all zeros; returning None keeps those
    entities unavailable instead of showing a misleading 0 V / 0 A.
    """

    def _value(data: EVMetrics) -> float | None:
        measurements = data.phases.get(phase)
        if measurements is None:
            return None
        value: float | None = getattr(measurements, attribute)
        return value

    return _value


@dataclass(frozen=True, kw_only=True)
class TuyaEVChargerSurplusControllerSensorDescription(SensorEntityDescription):
    value_fn: Callable[[SolarSurplusSnapshot], float | int | str | None]


CARD_ROLE_BY_SENSOR_KEY: dict[str, str] = {
    "current_l1": CARD_ROLE_CURRENT,
    "power_l1": CARD_ROLE_POWER,
    "voltage_l1": CARD_ROLE_VOLTAGE,
    "temperature": CARD_ROLE_TEMPERATURE,
    "work_state": CARD_ROLE_WORK_STATE,
    "selftest": CARD_ROLE_SELFTEST,
    "alarm": CARD_ROLE_ALARM,
}

CARD_ROLE_BY_SURPLUS_SENSOR_KEY: dict[str, str] = {
    "surplus_last_decision_reason": CARD_ROLE_LAST_DECISION,
    "surplus_raw_w": CARD_ROLE_SURPLUS_RAW,
    "surplus_effective_w": CARD_ROLE_SURPLUS_EFFECTIVE,
    "surplus_battery_discharge_over_limit_w": CARD_ROLE_SURPLUS_DISCHARGE_OVER_LIMIT,
    "surplus_target_current_a": CARD_ROLE_SURPLUS_TARGET_CURRENT,
}


SENSOR_DESCRIPTIONS: tuple[TuyaEVChargerSensorDescription, ...] = (
    TuyaEVChargerSensorDescription(
        key="voltage_l1",
        translation_key="voltage_l1",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLTAGE,
        suggested_display_precision=1,
        value_fn=lambda data: data.voltage_l1,
    ),
    TuyaEVChargerSensorDescription(
        key="current_l1",
        translation_key="current_l1",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.CURRENT,
        suggested_display_precision=1,
        value_fn=lambda data: data.current_l1,
    ),
    TuyaEVChargerSensorDescription(
        key="power_l1",
        translation_key="power_l1",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER,
        suggested_display_precision=2,
        value_fn=lambda data: data.power_l1,
    ),
    *(
        description
        for phase in ("l2", "l3")
        for description in (
            TuyaEVChargerSensorDescription(
                key=f"voltage_{phase}",
                translation_key=f"voltage_{phase}",
                native_unit_of_measurement=UnitOfElectricPotential.VOLT,
                state_class=SensorStateClass.MEASUREMENT,
                device_class=SensorDeviceClass.VOLTAGE,
                suggested_display_precision=1,
                value_fn=_phase_attr(phase.upper(), "voltage"),
            ),
            TuyaEVChargerSensorDescription(
                key=f"current_{phase}",
                translation_key=f"current_{phase}",
                native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
                state_class=SensorStateClass.MEASUREMENT,
                device_class=SensorDeviceClass.CURRENT,
                suggested_display_precision=1,
                value_fn=_phase_attr(phase.upper(), "current"),
            ),
            TuyaEVChargerSensorDescription(
                key=f"power_{phase}",
                translation_key=f"power_{phase}",
                native_unit_of_measurement=UnitOfPower.KILO_WATT,
                state_class=SensorStateClass.MEASUREMENT,
                device_class=SensorDeviceClass.POWER,
                suggested_display_precision=2,
                value_fn=_phase_attr(phase.upper(), "power"),
            ),
        )
    ),
    TuyaEVChargerSensorDescription(
        key="power_total",
        translation_key="power_total",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER,
        suggested_display_precision=2,
        value_fn=lambda data: data.total_power,
    ),
    TuyaEVChargerSensorDescription(
        key="energy_session",
        translation_key="energy_session",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # The charger has no lifetime meter, only a per-session counter that
        # resets. TOTAL_INCREASING is exactly the contract for that: Home
        # Assistant treats each reset as a new cycle and keeps a correct running
        # total, so this feeds the Energy Dashboard.
        state_class=SensorStateClass.TOTAL_INCREASING,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=2,
        value_fn=lambda data: data.session_energy_kwh,
    ),
    TuyaEVChargerSensorDescription(
        key="energy_total",
        translation_key="energy_total",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        # A lifetime meter that never resets, which is what the Energy dashboard
        # prefers over the session counter when the charger has one. It can miss a
        # reset of the session counter; this one cannot.
        state_class=SensorStateClass.TOTAL_INCREASING,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=2,
        value_fn=lambda data: data.total_energy_kwh,
    ),
    TuyaEVChargerSensorDescription(
        key="session_duration",
        translation_key="session_duration",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.session_duration_s,
    ),
    TuyaEVChargerSensorDescription(
        key="last_session_energy",
        translation_key="last_session_energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        # Frozen record of the previous session, so no state_class: it must not
        # be summed into long-term statistics.
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
        value_fn=lambda data: data.last_session_energy_kwh,
    ),
    TuyaEVChargerSensorDescription(
        key="last_session_duration",
        translation_key="last_session_duration",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.last_session_duration_s,
    ),
    TuyaEVChargerSensorDescription(
        key="temperature",
        translation_key="temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        suggested_display_precision=1,
        value_fn=lambda data: data.temperature,
    ),
    TuyaEVChargerSensorDescription(
        key="work_state",
        translation_key="work_state",
        value_fn=lambda data: data.work_state,
    ),
    TuyaEVChargerSensorDescription(
        key="work_state_debug",
        translation_key="work_state_debug",
        value_fn=lambda data: data.work_state_debug,
    ),
    TuyaEVChargerSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=list(STATUS_OPTIONS),
        value_fn=lambda data: data.status,
    ),
    TuyaEVChargerSensorDescription(
        key="evcc_status",
        translation_key="evcc_status",
        device_class=SensorDeviceClass.ENUM,
        options=list(EVCC_STATUS_OPTIONS),
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: evcc_status(data.status, data.total_power),
    ),
    TuyaEVChargerSensorDescription(
        key="downcounter",
        translation_key="downcounter",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.downcounter,
    ),
    TuyaEVChargerSensorDescription(
        key="selftest",
        translation_key="selftest",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.selftest,
    ),
    TuyaEVChargerSensorDescription(
        key="alarm",
        translation_key="alarm",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.alarm,
    ),
    TuyaEVChargerSensorDescription(
        key="adjust_current_options",
        translation_key="adjust_current_options",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: (
            ",".join(str(value) for value in data.adjust_current_options)
            if data.adjust_current_options
            else None
        ),
    ),
    TuyaEVChargerSensorDescription(
        key="product_variant",
        translation_key="product_variant",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.product_variant,
    ),
)

SURPLUS_CONTROLLER_SENSOR_DESCRIPTIONS: tuple[
    TuyaEVChargerSurplusControllerSensorDescription, ...
] = (
    TuyaEVChargerSurplusControllerSensorDescription(
        key="surplus_last_decision_reason",
        translation_key="surplus_last_decision_reason",
        entity_category=EntityCategory.DIAGNOSTIC,
        # An enum sensor, so the reason reads as a translated sentence instead of
        # `load_limit_no_headroom`. The options list is the DecisionReason enum,
        # which is exhaustive -- Home Assistant rejects a state outside it, so a
        # new reason without a translation fails loudly rather than silently.
        device_class=SensorDeviceClass.ENUM,
        options=[reason.value for reason in DecisionReason],
        value_fn=lambda snapshot: snapshot.last_decision_reason,
    ),
    TuyaEVChargerSurplusControllerSensorDescription(
        key="surplus_raw_w",
        translation_key="surplus_raw_w",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER,
        suggested_display_precision=0,
        value_fn=lambda snapshot: snapshot.raw_surplus_w,
    ),
    TuyaEVChargerSurplusControllerSensorDescription(
        key="surplus_effective_w",
        translation_key="surplus_effective_w",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER,
        suggested_display_precision=0,
        value_fn=lambda snapshot: snapshot.effective_surplus_w,
    ),
    TuyaEVChargerSurplusControllerSensorDescription(
        key="surplus_battery_discharge_over_limit_w",
        translation_key="surplus_battery_discharge_over_limit_w",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER,
        suggested_display_precision=0,
        value_fn=lambda snapshot: snapshot.battery_discharge_over_limit_w,
    ),
    TuyaEVChargerSurplusControllerSensorDescription(
        key="surplus_target_current_a",
        translation_key="surplus_target_current_a",
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.CURRENT,
        suggested_display_precision=0,
        value_fn=lambda snapshot: snapshot.target_current_a,
    ),
)


def _apply_default_visibility(
    descriptions: tuple[TuyaEVChargerSensorDescription, ...]
    | tuple[TuyaEVChargerSurplusControllerSensorDescription, ...],
) -> tuple[Any, ...]:
    """Create advanced sensors disabled, from the single policy in const.py."""
    return tuple(
        replace(description, entity_registry_enabled_default=False)
        if description.key in ADVANCED_ENTITY_KEYS
        else description
        for description in descriptions
    )


SENSOR_DESCRIPTIONS = _apply_default_visibility(SENSOR_DESCRIPTIONS)
SURPLUS_CONTROLLER_SENSOR_DESCRIPTIONS = _apply_default_visibility(
    SURPLUS_CONTROLLER_SENSOR_DESCRIPTIONS
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    _ = hass
    runtime_data: TuyaEVChargerRuntimeData = entry.runtime_data
    entities: list[SensorEntity] = [
        (TuyaEVChargerAlarmSensor if description.key == "alarm" else TuyaEVChargerSensor)(
            entry, runtime_data, description
        )
        for description in SENSOR_DESCRIPTIONS
    ]
    entities.extend(
        TuyaEVChargerSurplusControllerSensor(entry, runtime_data, description)
        for description in SURPLUS_CONTROLLER_SENSOR_DESCRIPTIONS
    )
    entities.extend(
        TuyaEVChargerVehicleEnergySensor(entry, runtime_data, vehicle)
        for vehicle in configured_vehicles(entry.options.get(CONF_VEHICLES, DEFAULT_VEHICLES))
    )
    entities.extend(
        TuyaEVChargerChargeCurveSensor(entry, runtime_data, vehicle)
        for vehicle in configured_vehicles(entry.options.get(CONF_VEHICLES, DEFAULT_VEHICLES))
    )
    # A single-car setup names no vehicles but still learns a curve under the
    # default key; give it one sensor so that curve is visible too.
    if not configured_vehicles(entry.options.get(CONF_VEHICLES, DEFAULT_VEHICLES)):
        entities.append(TuyaEVChargerChargeCurveSensor(entry, runtime_data, None))
    entities.append(TuyaEVChargerConnectionHealthSensor(entry, runtime_data))
    entities.append(TuyaEVChargerLastSessionCostSensor(entry, runtime_data))
    entities.append(TuyaEVChargerCurrentSessionCostSensor(entry, runtime_data))
    entities.append(TuyaEVChargerTotalCostSensor(entry, runtime_data))
    entities.append(TuyaEVChargerSessionHistorySensor(entry, runtime_data))
    async_add_entities(entities)


class TuyaEVChargerConnectionHealthSensor(TuyaEVChargerEntity, SensorEntity):
    """Share of polls the charger answered, with the details as attributes.

    A Tuya charger accepts a single local connection, so contention shows up as
    intermittent failures rather than a clean outage — invisible on any other
    entity, since the coordinator retries and the values simply go stale.
    """

    _attr_translation_key = "connection_health"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 1

    def __init__(self, entry: ConfigEntry, runtime_data: TuyaEVChargerRuntimeData) -> None:
        super().__init__(entry=entry, runtime_data=runtime_data)
        self._attr_unique_id = f"{runtime_data.identity}_connection_health"

    @property
    def available(self) -> bool:
        # Deliberately not gated on coordinator success: this sensor is most
        # useful precisely when the charger is unreachable.
        return True

    @property
    def native_value(self) -> float | None:
        rate: float | None = self.coordinator.connection_health["success_rate_pct"]
        return rate

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        health = dict(self.coordinator.connection_health)
        # The IP is already on the device page and the discovery record is a
        # diagnostics-sized blob; neither belongs in every state write.
        health.pop("last_discovery", None)
        return health


class _SessionCostSensor(TuyaEVChargerEntity, SensorEntity):
    """A cost, in the currency set in Home Assistant's general settings."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2

    @property
    def native_unit_of_measurement(self) -> str:
        return self.hass.config.currency


class TuyaEVChargerLastSessionCostSensor(_SessionCostSensor):
    """Estimated cost of the last completed session.

    Unavailable until a price is configured: showing 0 for every session would
    read as a working meter reporting free electricity.
    """

    _attr_translation_key = "last_session_cost"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, entry: ConfigEntry, runtime_data: TuyaEVChargerRuntimeData) -> None:
        super().__init__(entry=entry, runtime_data=runtime_data)
        self._attr_unique_id = f"{runtime_data.identity}_last_session_cost"

    @property
    def _latest(self) -> dict[str, Any] | None:
        history = self._runtime_data.session_history
        return history.latest if history is not None else None

    @property
    def available(self) -> bool:
        latest = self._latest
        return super().available and latest is not None and latest.get("cost") is not None

    @property
    def native_value(self) -> float | None:
        latest = self._latest
        return None if latest is None else latest.get("cost")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        latest = self._latest
        if latest is None:
            return None
        return {
            "ended_at": latest.get("ended_at"),
            "energy_kwh": latest.get("energy_kwh"),
            **_energy_origin(
                off_peak_kwh=latest.get("off_peak_kwh"),
                peak_kwh=latest.get("peak_kwh"),
                solar_kwh=latest.get("solar_kwh"),
                battery_kwh=latest.get("battery_kwh"),
            ),
            "estimated": latest.get("estimated", True),
            "vehicle": latest.get("vehicle"),
        }


def _energy_origin(
    *,
    off_peak_kwh: float | None,
    peak_kwh: float | None,
    solar_kwh: float | None,
    battery_kwh: float | None,
) -> dict[str, Any]:
    """Where a session's energy came from, as sensor attributes.

    None throughout on records written before the session meter existed.
    """
    if off_peak_kwh is None or peak_kwh is None:
        return dict.fromkeys(
            ("grid_kwh", "off_peak_kwh", "peak_kwh", "solar_kwh", "battery_kwh", "self_consumption")
        )
    local = (solar_kwh or 0.0) + (battery_kwh or 0.0)
    total = off_peak_kwh + peak_kwh + local
    return {
        "grid_kwh": round(off_peak_kwh + peak_kwh, 3),
        "off_peak_kwh": round(off_peak_kwh, 3),
        "peak_kwh": round(peak_kwh, 3),
        "solar_kwh": round(solar_kwh or 0.0, 3),
        "battery_kwh": round(battery_kwh or 0.0, 3),
        "self_consumption": round(100 * local / total, 1) if total > 0 else None,
    }


class TuyaEVChargerCurrentSessionCostSensor(_SessionCostSensor):
    """Cost of the session in progress, growing as the car charges.

    Each kWh is priced at the rate in force when it was drawn (see
    `SessionMeter`). Back to 0 once the session has been logged, where "Last
    session cost" takes over. No state class: a total that drops back to 0 on
    every session would read as negative spending in the statistics.
    """

    _attr_translation_key = "current_session_cost"

    def __init__(self, entry: ConfigEntry, runtime_data: TuyaEVChargerRuntimeData) -> None:
        super().__init__(entry=entry, runtime_data=runtime_data)
        self._attr_unique_id = f"{runtime_data.identity}_current_session_cost"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.cost_tracking_enabled

    @property
    def native_value(self) -> float:
        return round(self.coordinator.session_meter.cost, 4)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        meter = self.coordinator.session_meter
        return {
            "energy_kwh": round(meter.energy_kwh, 3),
            **_energy_origin(
                off_peak_kwh=meter.off_peak_kwh,
                peak_kwh=meter.peak_kwh,
                solar_kwh=meter.solar_kwh,
                battery_kwh=meter.battery_kwh,
            ),
            "estimated": meter.estimated,
        }


class TuyaEVChargerTotalCostSensor(_SessionCostSensor):
    """What the charger has cost so far, across sessions, never going back to 0.

    "Current session cost" returns to 0 once a session is logged, and the last
    increment of a session can arrive on the same poll as its end (an AFYEEV counter
    that moves in steps, #110): a utility meter fed by it loses that increment. This
    one keeps the closed sessions' cost and adds the running session's, so it only
    ever grows and a utility meter can integrate it. It counts from the version that
    introduced it.
    """

    _attr_translation_key = "total_cost"
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, entry: ConfigEntry, runtime_data: TuyaEVChargerRuntimeData) -> None:
        super().__init__(entry=entry, runtime_data=runtime_data)
        self._attr_unique_id = f"{runtime_data.identity}_total_cost"

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.cost_tracking_enabled

    @property
    def native_value(self) -> float:
        return round(self.coordinator.session_meter.lifetime_cost, 4)


class TuyaEVChargerSessionHistorySensor(TuyaEVChargerEntity, SensorEntity):
    """How many completed sessions are on record, with the log as attributes.

    The charger keeps exactly one session; this keeps the last few dozen, so
    "what did I charge last month" is answerable at all.
    """

    _attr_translation_key = "session_count"
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: ConfigEntry, runtime_data: TuyaEVChargerRuntimeData) -> None:
        super().__init__(entry=entry, runtime_data=runtime_data)
        self._attr_unique_id = f"{runtime_data.identity}_session_count"

    @property
    def native_value(self) -> int | None:
        history = self._runtime_data.session_history
        return None if history is None else len(history.sessions)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        history = self._runtime_data.session_history
        if history is None:
            return None
        return {
            "sessions": history.sessions,
            "total_energy_kwh": history.total_energy_kwh(),
            "total_cost": history.total_cost(),
        }


class TuyaEVChargerVehicleEnergySensor(TuyaEVChargerEntity, SensorEntity):
    """Cumulative energy attributed to one vehicle.

    Fed by the deltas of the charger's own lifetime counter, routed to whichever
    vehicle the "Active vehicle" select points at.
    """

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        entry: ConfigEntry,
        runtime_data: TuyaEVChargerRuntimeData,
        vehicle: str,
    ) -> None:
        super().__init__(entry=entry, runtime_data=runtime_data)
        self._vehicle = vehicle
        self._attr_name = f"{vehicle} energy"
        slug = re.sub(r"[^a-z0-9_]+", "_", vehicle.lower()).strip("_")
        self._attr_unique_id = f"{runtime_data.identity}_vehicle_energy_{slug}"

    @property
    def native_value(self) -> float | None:
        tracker = self._runtime_data.vehicle_tracker
        if tracker is None:
            return None
        return tracker.total_for(self._vehicle)


class TuyaEVChargerChargeCurveSensor(TuyaEVChargerEntity, SensorEntity):
    """The car's learned charge curve: its best observed power, with the full
    delivered-energy-versus-power shape in the attributes.

    Disabled by default -- the curve is a diagnostic for the departure planner and
    a nicety to plot, not something most dashboards need.
    """

    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        entry: ConfigEntry,
        runtime_data: TuyaEVChargerRuntimeData,
        vehicle: str | None,
    ) -> None:
        super().__init__(entry=entry, runtime_data=runtime_data)
        self._vehicle = vehicle
        label = vehicle or "car"
        self._attr_name = f"{label} charge curve"
        slug = re.sub(r"[^a-z0-9_]+", "_", label.lower()).strip("_")
        self._attr_unique_id = f"{runtime_data.identity}_charge_curve_{slug}"

    def _points(self) -> list[dict[str, float]]:
        curves = self._runtime_data.vehicle_curves
        if curves is None:
            return []
        return curves.points_for(self._vehicle)

    @property
    def native_value(self) -> float | None:
        """The peak of the learned curve -- what this car does at its best."""
        points = self._points()
        if not points:
            return None
        return max(point["power_kw"] for point in points)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        points = self._points()
        if not points:
            return None
        return {"curve": points}


_POWER_KEYS = frozenset({"power_total", "power_l1"})


class TuyaEVChargerSensor(TuyaEVChargerEntity, SensorEntity):
    entity_description: TuyaEVChargerSensorDescription

    def __init__(
        self,
        entry: ConfigEntry,
        runtime_data: TuyaEVChargerRuntimeData,
        description: TuyaEVChargerSensorDescription,
    ) -> None:
        card_role = CARD_ROLE_BY_SENSOR_KEY.get(description.key)
        card_index = CARD_ROLE_INDEX.get(card_role) if card_role is not None else None
        super().__init__(
            entry=entry,
            runtime_data=runtime_data,
            card_role=card_role,
            card_index=card_index,
        )
        self.entity_description = description
        self._attr_unique_id = f"{runtime_data.identity}_{description.key}"

    @property
    def native_value(self) -> float | int | str | None:
        data = self.coordinator.data
        if data is None:
            return None
        return self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is not None and data.power_estimated and self.entity_description.key in _POWER_KEYS:
            # The charger reports no power: this is the setpoint times the line voltage.
            return {"estimated": True}
        return None


class TuyaEVChargerAlarmSensor(RestoreEntity, TuyaEVChargerSensor):
    """The charger's alarm, with a readable reason and the last one it raised.

    The alarm DP is only in a read while the charger reports it: once it drops out
    the state goes back to unknown, and the user who looks afterwards (an alarm in
    the night, a restart) finds nothing. The last alarm is therefore kept, with the
    time this integration first saw it, and restored across restarts (#113).
    """

    def __init__(
        self,
        entry: ConfigEntry,
        runtime_data: TuyaEVChargerRuntimeData,
        description: TuyaEVChargerSensorDescription,
    ) -> None:
        super().__init__(entry, runtime_data, description)
        self._last_alarm: str | None = None
        self._last_alarm_seen_at: str | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        previous = await self.async_get_last_state()
        if previous is not None:
            raw = previous.attributes.get("last_alarm")
            seen_at = previous.attributes.get("last_alarm_seen_at")
            self._last_alarm = raw if isinstance(raw, str) else None
            self._last_alarm_seen_at = seen_at if isinstance(seen_at, str) else None
        self._note_alarm()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._note_alarm()
        super()._handle_coordinator_update()

    def _note_alarm(self) -> None:
        data = self.coordinator.data
        current = data.alarm if data is not None else None
        if current is not None and current != self._last_alarm:
            self._last_alarm = current
            self._last_alarm_seen_at = dt_util.now().isoformat()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes: dict[str, Any] = dict(self._attr_extra_state_attributes or {})
        data = self.coordinator.data
        current = data.alarm if data is not None else None
        for prefix, raw in (("", current), ("last_", self._last_alarm)):
            code = alarm_code(raw)
            if code is not None:
                attributes[f"{prefix}code"] = code
                reason = alarm_reason(code)
                if reason is not None:
                    attributes[f"{prefix}reason"] = reason
        if self._last_alarm is not None:
            attributes["last_alarm"] = self._last_alarm
            attributes["last_alarm_seen_at"] = self._last_alarm_seen_at
        return attributes


class TuyaEVChargerSurplusControllerSensor(TuyaEVChargerEntity, SensorEntity):
    entity_description: TuyaEVChargerSurplusControllerSensorDescription

    def __init__(
        self,
        entry: ConfigEntry,
        runtime_data: TuyaEVChargerRuntimeData,
        description: TuyaEVChargerSurplusControllerSensorDescription,
    ) -> None:
        card_role = CARD_ROLE_BY_SURPLUS_SENSOR_KEY.get(description.key)
        card_index = CARD_ROLE_INDEX.get(card_role) if card_role is not None else None
        super().__init__(
            entry=entry,
            runtime_data=runtime_data,
            card_role=card_role,
            card_index=card_index,
        )
        self.entity_description = description
        self._attr_unique_id = f"{runtime_data.identity}_{description.key}"
        self._unsub_listener: Callable[[], None] | None = None

    @property
    def native_value(self) -> float | int | str | None:
        controller = self._runtime_data.solar_surplus_controller
        if controller is None:
            return None
        return self.entity_description.value_fn(controller.snapshot)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The reasoning behind the value, on the decision-reason sensor only.

        The other surplus sensors are plain numbers; attaching a trace to each
        would repeat the same payload several times per update.
        """
        if self.entity_description.key != "surplus_last_decision_reason":
            return None
        controller = self._runtime_data.solar_surplus_controller
        if controller is None:
            return None
        return controller.snapshot.decision_trace or None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        controller = self._runtime_data.solar_surplus_controller
        if controller is None:
            return

        @callback
        def _handle_update() -> None:
            self.async_write_ha_state()

        self._unsub_listener = controller.async_add_update_listener(_handle_update)

    async def async_will_remove_from_hass(self) -> None:
        if self._unsub_listener is not None:
            self._unsub_listener()
            self._unsub_listener = None
        await super().async_will_remove_from_hass()
