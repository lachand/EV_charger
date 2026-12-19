"""What `allowed_currents()` must hold for any charger, however odd its report.

A charger's DPs are decoded from firmware we have seen one unit of. When one of them
turns out to be zero, negative, absurd or missing, the range of offered currents must
still be a usable one: an empty range makes the current number entities fail to load
(`min()` of an empty sequence, #136), and an unsorted or out-of-range one makes the
regulation write currents the charger or the circuit cannot take.

The grid below is deliberately larger than any real charger: the invariants are
cheap, and the next odd firmware is the one we have not seen.
"""

from __future__ import annotations

import itertools
import types

import pytest

HARDWARE_MAX = [None, 0, -1, 1, 5, 6, 7, 16, 32, 63, 1000]
PRESETS = [None, [], [6, 8, 10, 13, 16], [6, 8, 10], [0], [32], [10, 6], [5]]
OPTIONS = [
    {},
    {"continuous_current": True},
    {"continuous_current": False},
    {"continuous_current": True, "max_charge_current_a": 16, "min_charge_current_a": 6},
    {"continuous_current": False, "max_charge_current_a": 10, "max_comfort_current_a": 8},
    {"max_charge_current_a": 0, "min_charge_current_a": 0},
    {"max_comfort_current_a": 99, "min_charge_current_a": 99},
    {"min_charge_current_a": 40, "max_charge_current_a": 10},
]


def _data(max_cfg, presets):
    return types.SimpleNamespace(max_current_cfg=max_cfg, adjust_current_options=presets)


CASES = list(itertools.product(HARDWARE_MAX, PRESETS, range(len(OPTIONS))))


@pytest.mark.parametrize("comfort_limit", [True, False])
@pytest.mark.parametrize(("max_cfg", "presets", "option_index"), CASES)
def test_the_offered_currents_are_never_empty_and_always_ordered(
    max_cfg, presets, option_index, comfort_limit
):
    from tuya_ev_charger.helpers import allowed_currents

    result = allowed_currents(
        _data(max_cfg, presets), OPTIONS[option_index], comfort_limit=comfort_limit
    )

    assert result, f"no current offered for {max_cfg=} {presets=} {OPTIONS[option_index]=}"
    assert list(result) == sorted(set(result))
    assert min(result) <= max(result)


@pytest.mark.parametrize("max_cfg", HARDWARE_MAX)
def test_without_data_or_options_the_global_range_is_offered(max_cfg):
    from tuya_ev_charger.const import ALLOWED_CURRENTS
    from tuya_ev_charger.helpers import allowed_currents

    assert allowed_currents(None, None) == tuple(
        range(min(ALLOWED_CURRENTS), max(ALLOWED_CURRENTS) + 1)
    )


@pytest.mark.parametrize("max_cfg", [0, -3, None])
def test_an_unusable_hardware_ceiling_does_not_narrow_the_range(max_cfg):
    from tuya_ev_charger.helpers import allowed_currents

    assert allowed_currents(_data(max_cfg, None), {"continuous_current": True}) == allowed_currents(
        _data(None, None), {"continuous_current": True}
    )


@pytest.mark.parametrize("max_cfg", [16, 32])
def test_the_hardware_ceiling_is_never_exceeded(max_cfg):
    from tuya_ev_charger.helpers import allowed_currents

    for options in OPTIONS:
        assert max(allowed_currents(_data(max_cfg, None), options)) <= max(max_cfg, 6)
