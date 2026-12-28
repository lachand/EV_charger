"""Optional Tuya Cloud helpers.

Used to obtain device *credentials* and the product's published description —
never telemetry. Three purposes:

* config flow: list the user's devices so device_id/local_key can be filled in
  automatically instead of being copied by hand;
* runtime: re-download the local_key after the charger is re-paired, since
  re-pairing rotates the key and silently breaks local control;
* diagnostics: download the product's Thing Model (code, type, range of every DP) so a
  device report carries it. Read-only, and only when cloud credentials are configured.

Every call here performs network I/O (``tinytuya.Cloud`` requests a token in its
constructor), so all of it must run in an executor.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import tinytuya
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_CLOUD_API_KEY,
    CONF_CLOUD_API_SECRET,
    CONF_CLOUD_REGION,
    CONF_DEVICE_ID,
    DEFAULT_CLOUD_REGION,
)
from .thing_model import compare_with_read, parse_thing_model

LOGGER = logging.getLogger(__name__)

# tinytuya makes several HTTPS calls (token, then the device list) with its own
# timeouts; this only keeps a hung one from stalling the config flow or a poll.
CLOUD_TIMEOUT_S = 30
CLOUD_REQUEST_KEYS = (CONF_CLOUD_API_KEY, CONF_CLOUD_API_SECRET, CONF_DEVICE_ID)


class TuyaCloudError(Exception):
    """Raised when the Tuya Cloud API cannot be queried."""


def _sync_fetch_devices(
    region: str,
    api_key: str,
    api_secret: str,
    device_id: str | None,
) -> list[dict[str, Any]]:
    """Blocking Tuya Cloud device listing — run in an executor.

    Credentials are always passed explicitly so ``tinytuya`` never falls back to
    reading its ``tinytuya.json`` config file from the working directory.
    """
    try:
        cloud = tinytuya.Cloud(
            apiRegion=region,
            apiKey=api_key,
            apiSecret=api_secret,
            apiDeviceID=device_id or None,
        )
    except Exception as err:
        raise TuyaCloudError(f"Tuya Cloud authentication failed: {err}") from err

    if getattr(cloud, "error", None):
        raise TuyaCloudError(f"Tuya Cloud authentication failed: {cloud.error}")

    try:
        devices: Any = cloud.getdevices()
    except Exception as err:
        raise TuyaCloudError(f"Tuya Cloud device listing failed: {err}") from err

    # getdevices() returns a list normally, or an error_json dict on failure.
    if isinstance(devices, dict):
        raise TuyaCloudError(f"Tuya Cloud returned an error: {devices}")
    if not isinstance(devices, list):
        raise TuyaCloudError("Unexpected Tuya Cloud device list payload.")

    return [dev for dev in devices if isinstance(dev, dict) and dev.get("id")]


async def async_fetch_devices(
    hass: HomeAssistant,
    region: str,
    api_key: str,
    api_secret: str,
    device_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return the user's Tuya devices (each with its ``key`` = local_key)."""
    try:
        async with asyncio.timeout(CLOUD_TIMEOUT_S):
            return await hass.async_add_executor_job(
                _sync_fetch_devices, region, api_key, api_secret, device_id
            )
    except TimeoutError as err:
        raise TuyaCloudError("Tuya Cloud did not answer in time.") from err


async def async_fetch_local_key(
    hass: HomeAssistant,
    region: str,
    api_key: str,
    api_secret: str,
    device_id: str,
) -> str | None:
    """Return the current local_key for ``device_id``, or None if not found."""
    devices = await async_fetch_devices(hass, region, api_key, api_secret, device_id)
    for device in devices:
        if str(device.get("id", "")).strip() == str(device_id).strip():
            key = str(device.get("key", "") or "").strip()
            return key or None
    return None


def _sync_fetch_thing_model(
    region: str, api_key: str, api_secret: str, device_id: str
) -> dict[str, Any]:
    """Blocking "Query Things Data Model" request — run in an executor."""
    try:
        cloud = tinytuya.Cloud(
            apiRegion=region,
            apiKey=api_key,
            apiSecret=api_secret,
            apiDeviceID=device_id,
        )
    except Exception as err:
        raise TuyaCloudError(f"Tuya Cloud authentication failed: {err}") from err
    if getattr(cloud, "error", None):
        raise TuyaCloudError(f"Tuya Cloud authentication failed: {cloud.error}")
    try:
        answer: Any = cloud.cloudrequest(f"/v2.0/cloud/thing/{device_id}/model")
    except Exception as err:
        raise TuyaCloudError(f"Tuya Cloud Thing Model request failed: {err}") from err
    if not isinstance(answer, dict):
        raise TuyaCloudError("Unexpected Tuya Cloud Thing Model payload.")
    if answer.get("success") is False or "Error" in answer:
        # The code and message say which API service the project still has to subscribe to.
        detail = answer.get("msg") or answer.get("Error") or answer.get("code") or "unknown"
        raise TuyaCloudError(f"Tuya Cloud refused the Thing Model request: {detail}")
    return answer


def has_cloud_credentials(entry: ConfigEntry) -> bool:
    """Whether the entry holds what a Tuya Cloud request needs."""
    data = entry.data
    return all(str(data.get(key, "")).strip() for key in CLOUD_REQUEST_KEYS)


async def async_thing_model_report(
    hass: HomeAssistant,
    entry: ConfigEntry,
    dps: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """The Thing Model and its comparison with ``dps``, or None without cloud credentials.

    Never raises: a diagnostics download or a profile-assistant run must not fail because
    the cloud is slow, the project's trial expired or an API service is not subscribed.
    """
    if not has_cloud_credentials(entry):
        return None
    data = entry.data
    api_key = str(data[CONF_CLOUD_API_KEY]).strip()
    api_secret = str(data[CONF_CLOUD_API_SECRET]).strip()
    device_id = str(data[CONF_DEVICE_ID]).strip()
    region = str(data.get(CONF_CLOUD_REGION, DEFAULT_CLOUD_REGION)).strip() or DEFAULT_CLOUD_REGION
    try:
        async with asyncio.timeout(CLOUD_TIMEOUT_S):
            answer = await hass.async_add_executor_job(
                _sync_fetch_thing_model, region, api_key, api_secret, device_id
            )
        model = parse_thing_model(answer)
    except (TuyaCloudError, ValueError, TimeoutError) as err:
        message = str(err) or "Tuya Cloud did not answer in time."
        return {"error": message.replace(device_id, "<device id>")}
    report: dict[str, Any] = {**model}
    if dps:
        report["comparison"] = compare_with_read(model, dps)
    return report
