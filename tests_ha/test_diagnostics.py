"""Diagnostics go into public issues: check the secrets are gone with Home Assistant's own redactor."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.tuya_ev_charger.const import DOMAIN
from custom_components.tuya_ev_charger.diagnostics import async_get_config_entry_diagnostics

from .conftest import AFYEEV_CHARGING, FakeDevice


async def test_the_dump_keeps_the_secrets_out_and_carries_the_assistant_report(
    hass: HomeAssistant, fake_charger: type[FakeDevice]
) -> None:
    fake_charger.dps = dict(AFYEEV_CHARGING)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="bf0123456789abcdef",
        data={
            "host": "192.168.1.50",
            "device_id": "bf0123456789abcdef",
            "local_key": "0123456789abcdef",
            "protocol_version": "3.5",
            "charger_profile": "afyeev_v1",
            "cloud_api_secret": "CLOUDSECRET",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    dump = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(dump, default=str)

    for secret in ("0123456789abcdef", "bf0123456789abcdef", "192.168.1.50", "CLOUDSECRET"):
        assert secret not in text, f"{secret} would be published"
    report = dump["profile_assistant"]
    assert report["suggested_profile"] == "afyeev_v1"
    assert report["proposed_mapping"]["kind"] == "builtin"
