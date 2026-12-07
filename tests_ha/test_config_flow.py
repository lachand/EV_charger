"""The setup flow, driven through Home Assistant's real flow manager."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ev_charger.const import DOMAIN

from .conftest import AFYEEV_CHARGING, QCCDZ_IDLE, FakeDevice

CREDENTIALS = {
    "host": "192.168.1.50",
    "device_id": "bf0123456789abcdef",
    "local_key": "0123456789abcdef",
    "protocol_version": "3.5",
    "charger_profile": "depow_v2",
}


async def _submit(hass: HomeAssistant, **overrides: Any) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"mode": "manual"})
    assert result["step_id"] == "credentials"
    # The entry is not set up here: only what the flow stores is under test.
    with patch("custom_components.tuya_ev_charger.async_setup_entry", return_value=True):
        return await hass.config_entries.flow.async_configure(
            result["flow_id"], {**CREDENTIALS, **overrides}
        )


async def test_the_default_profile_gives_way_to_the_layout_the_charger_reports(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(QCCDZ_IDLE)

    result = await _submit(hass)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"]["charger_profile"] == "qccdz_v1"


async def test_the_afyeev_layout_is_recognised_at_setup(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(AFYEEV_CHARGING)

    result = await _submit(hass)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"]["charger_profile"] == "afyeev_v1"


async def test_a_profile_chosen_on_purpose_is_kept(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(QCCDZ_IDLE)

    result = await _submit(hass, charger_profile="feyree_v1")

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"]["charger_profile"] == "feyree_v1"


async def test_a_layout_nobody_knows_keeps_the_selected_profile(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = {"1": True}

    result = await _submit(hass)

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"]["charger_profile"] == "depow_v2"


async def test_the_same_charger_cannot_be_added_twice(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(QCCDZ_IDLE)
    MockConfigEntry(
        domain=DOMAIN, unique_id=CREDENTIALS["device_id"], data=CREDENTIALS
    ).add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"mode": "manual"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], CREDENTIALS)

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"
