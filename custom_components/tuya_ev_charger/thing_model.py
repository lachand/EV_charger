"""The charger's Tuya *Thing Model*, and what it says about a local read.

A DP dump gives values and no meaning. Tuya publishes, for every product, the code,
type, range and access of each data point (the "Query Things Data Model" call of the
IoT Platform API Explorer). This module turns that answer into a short list and
compares it with what the charger really reports locally, so a device report carries
the answer instead of asking for it.

Pure functions, no I/O: the cloud request is in ``cloud.py``.
"""

from __future__ import annotations

import json
from typing import Any

# Chinese names and free-text descriptions are the only documentation of some vendor
# DPs ("host heartbeat"), but a few are paragraphs; keep reports readable.
_TEXT_LIMIT = 120


def parse_thing_model(payload: Any) -> dict[str, Any]:
    """The compact model from the cloud answer; raises ``ValueError`` when it has none.

    The answer is ``{"result": {"model": "<JSON text>"}}``: the model is a JSON document
    inside a string. A model that is already a dict is accepted too.
    """
    result = payload.get("result") if isinstance(payload, dict) else None
    model: Any = result.get("model") if isinstance(result, dict) else None
    if model is None and isinstance(payload, dict) and "services" in payload:
        model = payload
    if isinstance(model, str):
        try:
            model = json.loads(model)
        except ValueError as err:
            raise ValueError("the Thing Model is not valid JSON") from err
    if not isinstance(model, dict):
        raise ValueError("no Thing Model in the answer")

    properties: list[dict[str, Any]] = []
    for service in model.get("services") or []:
        if not isinstance(service, dict):
            continue
        for prop in service.get("properties") or []:
            if isinstance(prop, dict) and isinstance(prop.get("abilityId"), int):
                properties.append(_compact_property(prop))
    properties.sort(key=lambda p: p["dp"])
    return {"model_id": model.get("modelId"), "properties": properties}


def _compact_property(prop: dict[str, Any]) -> dict[str, Any]:
    raw_spec = prop.get("typeSpec")
    spec: dict[str, Any] = raw_spec if isinstance(raw_spec, dict) else {}
    out: dict[str, Any] = {
        "dp": prop["abilityId"],
        "code": prop.get("code"),
        "access": prop.get("accessMode"),
        "type": spec.get("type"),
    }
    for key in ("min", "max", "scale", "step", "unit", "maxlen", "range", "label"):
        value = spec.get(key)
        if value not in (None, "", []):
            out[key] = value
    for key in ("name", "description"):
        text = str(prop.get(key) or "").strip()
        if text:
            out[key] = text[:_TEXT_LIMIT]
    return out


def compare_with_read(model: dict[str, Any], dps: dict[str, Any]) -> dict[str, Any]:
    """What the model and a local read say about each other.

    * ``reported_not_in_model``: DPs the charger sends that the model does not describe;
    * ``in_model_not_reported``: DPs the model describes that the read does not carry
      (normal for write-only or on-request ones, but it is where a missing value hides);
    * ``mismatches``: a reported value outside the model's own range or enum.
    """
    by_dp = {str(p["dp"]): p for p in model.get("properties", [])}
    reported = {str(k) for k in dps}
    mismatches: list[dict[str, Any]] = []
    for dp_id in sorted(reported & by_dp.keys(), key=int):
        problem = _value_problem(by_dp[dp_id], dps[dp_id])
        if problem:
            mismatches.append(
                {"dp": int(dp_id), "code": by_dp[dp_id].get("code"), "problem": problem}
            )
    return {
        "reported_not_in_model": sorted((reported - by_dp.keys()), key=_dp_sort_key),
        "in_model_not_reported": [
            {"dp": int(k), "code": by_dp[k].get("code"), "access": by_dp[k].get("access")}
            for k in sorted(by_dp.keys() - reported, key=int)
        ],
        "mismatches": mismatches,
    }


def _dp_sort_key(value: str) -> tuple[int, str]:
    return (int(value), value) if value.isdigit() else (10**6, value)


def _value_problem(prop: dict[str, Any], value: Any) -> str | None:
    kind = prop.get("type")
    if kind == "value":
        if isinstance(value, bool) or not isinstance(value, int | float):
            return f"expected a number, got {type(value).__name__}"
        low, high = prop.get("min"), prop.get("max")
        if isinstance(low, int | float) and value < low:
            return f"{value} is below the model's minimum {low}"
        if isinstance(high, int | float) and value > high:
            return f"{value} is above the model's maximum {high}"
    elif kind == "enum":
        allowed = prop.get("range")
        if isinstance(allowed, list) and value not in allowed:
            return f"{value!r} is not one of {allowed}"
    elif kind == "bool":
        if not isinstance(value, bool):
            return f"expected a boolean, got {type(value).__name__}"
    elif kind == "string":
        limit = prop.get("maxlen")
        if not isinstance(value, str):
            return f"expected a string, got {type(value).__name__}"
        if isinstance(limit, int) and len(value) > limit:
            return f"{len(value)} characters, the model allows {limit}"
    return None
