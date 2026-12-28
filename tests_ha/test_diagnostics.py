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


async def test_the_dump_and_the_assistant_carry_the_thing_model_when_cloud_credentials_exist(
    hass: HomeAssistant, fake_charger: type[FakeDevice], monkeypatch
) -> None:
    import pathlib

    from custom_components.tuya_ev_charger import cloud

    payload = json.loads(
        (
            pathlib.Path(__file__).parent.parent / "tests/fixtures/thing_model_000003s9mj.json"
        ).read_text(encoding="utf-8")
    )
    asked: list[str] = []

    def fake_request(region, api_key, api_secret, device_id):
        asked.append(device_id)
        return payload

    monkeypatch.setattr(cloud, "_sync_fetch_thing_model", fake_request)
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
            "cloud_api_key": "KEY",
            "cloud_api_secret": "CLOUDSECRET",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    dump = await async_get_config_entry_diagnostics(hass, entry)
    assert dump["thing_model"]["model_id"] == "000003s9mj"
    assert "mismatches" in dump["thing_model"]["comparison"]
    assert asked == ["bf0123456789abcdef"]

    events = []
    hass.bus.async_listen(f"{DOMAIN}_profile_assistant", events.append)
    await hass.services.async_call(DOMAIN, "profile_assistant", {}, blocking=True)
    await hass.async_block_till_done()
    assert events[0].data["report"]["thing_model"]["model_id"] == "000003s9mj"
    assert len(asked) == 2
