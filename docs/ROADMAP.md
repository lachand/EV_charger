# Roadmap

Working document for the improvement effort that followed the **2.13.2** audit.
It replaces the previous roadmap (2.3.0 → 2.13.x), which described a finished
piece of work and would have misled anyone picking this up cold.

Reading this file alone should be enough to resume without re-auditing the repo.
**Update it in the same commit as the work it describes — never afterwards.**

---

## Resume here

- **Current version:** 2.29.0. The detail below stops at 2.26.2: for 2.27 to 2.29 see `CHANGELOG.md`
  (each release lists what changed, and README's *Upgrading* section what to check).
- **Charge denied after a reboot (unreleased):** seen on a `depow_v2` unit: DP
  109 `IDLEINS` and DP 140 false while the car drew, DP 102 still updating.
  `charging_evidence.py` now believes the energy counter after two rises and
  holds that for 10 min past the last one; an accepted charge command or a new
  DP 109 state drops the evidence, and a reading older than the hold is no
  baseline. Known limits: a frozen DP 102 current with an unchanged state widens
  the protection caps for up to 10 min (not letting a rebuilt reading widen a
  cap was left until a dump shows DP 102's behaviour); below about 0.6 kW the
  guard never arms. Ruled out: partial updates (every
  poll is a full `status()`), stale state after reconnect (one connection per
  call) and a guard on the reboot button (the status it would test was the wrong
  value). `qccdz`, `feyree` and `custom_json` are left alone: no case seen.
  **To confirm at the next occurrence:** a raw dump of DP 101/102/104/109/140
  (is DP 102 L1 the real current? what is the DP 104 `v:400` alarm?), and
  whether a stop is obeyed — DP 140 already reads false, so the read-back cannot
  tell.
- **2.26.2**: follow-up to #41, two points raised before replying to the
  reporter. (1) "Triphase isn't 220V" — verified false concern, French
  triphase is 3×230V phase-to-neutral, same nominal as single-phase; but
  `_parse_phases` (`tuya_ev_charger.py`) already decodes a real L1 voltage
  every poll regardless of charging state, so using it instead of a fixed
  230 is a genuine accuracy win — solar-heavy grids commonly run above
  nominal from PV export, so a real-vs-assumed gap specifically risks the
  protection caps overshooting. New `_line_voltage(data)` helper
  (`solar_surplus.py`), threaded into the same four call sites 2.26.1
  touched. (2) "Can't L1/L2/L3 auto-detect 3-phase?" — partially, but the
  risk is asymmetric: a 3-phase-*capable* charger wired to only one phase
  could report a spurious reading on the unused phase, and a single-phase
  install misdetected as three-phase would divide by 3x too little — the
  same over-draw risk as #41 itself, whereas the reverse mistake is merely
  suboptimal. So detection now drives a **Repairs suggestion only**
  (`ConfigProblem.INSTALLATION_PHASES_LIKELY_THREE`, same shape as the
  existing grid-sign-inversion check in `config_problems()`), never the
  calculation — `Installation phases` stays the sole authority.
  `async_sync_config_problems` already iterates every `ConfigProblem`, so
  the new enum value needed no new `repairs.py` code, only its translation.
  8 new tests; two of them spot-verified by reverting the fix and
  confirming they caught it.
- **2.26.1**: surplus targeting and both protection caps
  (`max_house_power_w`/`max_inverter_power_w`) assumed a single-phase
  charger — every watts-to-amps conversion in `surplus_decision.py` divided
  by 230 V alone, with no notion anywhere of phase count (#41, reported by
  @fcal1986: 3-phase charger targeted up to 3x the correct current on
  surplus). Worse than the reported symptom: the same bug meant the two
  protection caps let through ~3x their configured limit on a 3-phase
  install, a safety gap found while fixing the surplus complaint, not
  mentioned in the report itself. Fixed with a `phases: int = 1` parameter
  threaded through `current_supported_by`/`cap_to_available_power` and a new
  **Installation phases** (1/3) option, defaulting to 1 so nobody sees a
  change without opting in — existing 3-phase installs must set it
  explicitly, since phase count cannot be auto-detected reliably from the
  already-decoded per-phase L1/L2/L3 readings. 16 new tests (extended
  parametrize in `test_surplus_decision.py` plus 5 new controller-level
  tests reproducing the report end to end, the two caps, and the
  departure-deadline power estimate, which had the same bug in the other
  direction).
- **2.26.0**: **B10**, critical peak pricing. First draft parsed a Tempo
  colour sensor directly (`"Rouge"`/`"Bleu"`/`"Blanc"`) — rejected in review:
  hard-coding one French supplier's scheme would lock out users on other
  tariffs, other countries, or schemes with a different number of tiers.
  Shipped instead as a source-agnostic boolean **Critical peak sensor**
  option, the same shape as the existing off-peak sensor
  (`binary_sensor`/`input_boolean` + invert), which the user templates
  themselves from whatever signal they have (Tempo colour, spot price, ...).
  On, during peak hours, it suppresses the departure-deadline override —
  `charge_planner.py::plan_charge()` gained `ChargeWindow.CRITICAL_PEAK`,
  checked before the existing deadline branch. `_gate_tariff` needed no
  change at all: `tariff_reason` was already derived generically from
  `plan.window.value`, so the new window's translated reason flowed through
  for free — the kind of reuse the gate architecture is meant to buy. 7 new
  tests (2 pure-planner, 5 controller-level via the `Harness`, including one
  closing a small pre-existing gap: a plain deadline-overrides-peak-hours
  scenario had only ever been tested at the pure-planner level, never end to
  end). `force_charge` remains an explicit override, untouched.
- **Test-coverage audit (2026-09-21, no release — test-only):** #43 was a real
  branch with zero coverage at any level, silently doing nothing instead of
  starting a charge. Audited the decision layer, the orchestration layer and
  the entity platforms for the same shape of gap before starting B10. Added 28
  tests (556 → 584), no production code changed — every one pins behaviour
  already correct today, spot-verified by breaking one (the SOC threshold
  coupling in `number.py`) and confirming the test caught it. Covered:
  `_gate_protection_reduce`'s reduce-to-cap write, `session_limit_reason`'s
  priority, the min-runtime guard, `_gate_grid_sensor`'s own verdict,
  `plan_charge()` with an unresolved charge power, three write-failure paths
  in `solar_surplus.py` (plain ramp adjustment, stop, both force-charge
  branches), a new `tests/test_sensor.py` (the file had zero tests before —
  only static `SENSOR_DESCRIPTIONS` metadata was checked elsewhere), and
  `TuyaEVChargerScheduleSwitch`/`SurplusModeSwitch`/`SurplusOptionNumber`,
  which also had none. **Deferred to a follow-up pass** (lower risk —
  resilience/config-hygiene, not "charges silently in the wrong state"):
  `coordinator.py`'s relocate/key-refresh/retry paths, per-key coverage of
  `LIVE_APPLIABLE_OPTION_KEYS`, `repairs.py`'s issue creation, `button.py`'s
  reboot success path. Full list in the commit message
  (`test: close the coverage gaps of the same shape as #43`).
- **2.25.1**: off-peak windows and the off-peak sensor had no effect with surplus
  mode off (#43, reported by @nilsburg). `_gate_tariff` handled two cases —
  stop outside the window, force-start for an urgent departure deadline — but
  never started a charge for the plain "inside the window, no deadline" case,
  so evaluation fell through to the mode-disabled gate and did nothing, even
  though off-peak windows have started charges without surplus since 2.7.0.
  Neither `test_charge_gates.py` (3 tariff tests, none on this case) nor
  `test_surplus_state_machine.py` (8 off-peak-resolution tests, none on this
  tier) caught it. Fixed with a third branch in `_gate_tariff`, plus 3 new
  gate-level tests and 1 new controller-level end-to-end test reproducing the
  report directly.
- **2.25.0**: `switch.force_charge`, a discoverable front for `force_charge_for`
  (requested on #22 and #36 — the service was "the hardest one to find"). On
  forces the highest current the caps allow; off cancels it. Also fixed:
  `force_charge_for` called with no `current_a` charged at the *minimum*
  available current instead of the documented maximum (`requested = ... or 0`
  sent an omitted request through the same "nothing affordable" path as an
  explicit request below the ladder) — found while building the switch, which
  always passes an explicit current and so never hit it. #38 closed
  (`Command rejected for DP 140` confirmed fixed by 3 reporters on 2.24.0).
  #34 narrowed to a charger-side Wi-Fi/module wedge (grinder1337's timing log +
  a `tuya_autodetect_test.py` before/after with the *same* local_key) — not a
  code fix, replied explaining the reauth banner will still fire on a long
  outage and that only a power-cycle clears it, nothing built (no blueprint,
  by choice, for now). #39 still waiting on reporter data. **#35 is settled
  (2026-11-12):** the `feat/updatedps-metrics-refresh` branch (UPDATEDPS nudge
  for DP 102 on every poll) was tested on real hardware and the module ignores
  it — readings stay frozen ~10 min unless the Tuya app holds a persistent
  connection, and the vendor confirmed this is a platform log-quota limit on
  firmware 7.x, so no firmware fix is coming (and pressing them was deliberately
  stopped to avoid regressions on the smaller chargers). Control (start/stop,
  setpoint) is unaffected. Documented in the README's Compatibility list with
  the external-meter workaround (Shelly Pro EM etc.) for live telemetry and
  surplus regulation. **Update (2026-12-26):** the workaround is now an option, not a recipe:
  `ev_power_sensor_entity_id` reads a meter on the charger's line live in the regulation and the
  caps, and the opt-in `stale_readings_use_setpoint_s` falls back to the setpoint's power (an
  upper bound, surplus only) once a charge shows no new reading for that long; `readings_stale`
  on the connection health says when it applies. The one in-integration alternative — a persistent push
  listener (`XenonDevice.receive()` + heartbeat on the held socket) — was built
  as PR #104 (`d9dd7cc`) and **tested negative on hardware (2026-11-19,
  @herve-elter)**: the module does not push DP reports to a local persistent
  subscriber, the Tuya app's live effect is cloud-side. PR closed unmerged;
  the branch is kept referenced in #35 only. **Tested again (2026-12-28), idle charger, firmware 1.9.7, car absent, integration disabled,
`tools/capture_dps.py` from the Home Assistant box.** Baseline, 8 min: DP 102 never moves (the
integration had seen 43 min without a change). Writing DP 188 every 20 s for 25 min: DP 102 changed
9 times, 8 of them in the first 5 minutes after the first write woke the charger (`SLEEP` to `IDLE`),
then once in the next 20 minutes. Writing DP 150 back with its own value every 20 s for 14 min: no
change in DP 102. A *single* write from `SLEEP`: DP 188 gave a changed DP 102 12 s later, DP 150 woke
the charger (DP 109 changed) with no change in DP 102 for the next 5 minutes. After each write the
charger falls back to `SLEEP` about 5 minutes later and serves its cache again. `updatedps` of
150-160 and 180-190 returns nothing new: DP 153, 154, 190 do not exist on this firmware.
Reading: a DP 188 write makes the module give **one fresh DP 102 right after it wakes**, it does not
keep the readings live, and it was only tried at rest (the readings that matter are the ones during
a charge, #35). Not worth an option on this evidence. DP 189 (`dp_num`) is no freshness indicator:
it moves while DP 102 stays frozen. The Thing Model request is now in the README and the device
report template.
- **Roadmap correction (2026-09-14):** chasing "next concrete action: B3" found
  it already shipped — **B2 and B3 were both done in 2.15.0** (`eb14c62`,
  "the surplus decision explains itself, and can be asked in advance"; the
  CHANGELOG's 2.15.0 entry documents the `dry_run_surplus` half). The Phases
  table still had phase 2 at "🔄 next" and the proposals table at ⬜ for both —
  never corrected after landing. Fixed below. Left alone for now: phase 6's
  own row still lists A3 (already ✅ 2.20.0) alongside the genuinely open
  B8/B9/B10, and A6 mixes a done item (`dry_run_surplus`) with still-unused
  constants (`DP_DO_RESET`, `DP_EARCH_FREE_CFG`, `DP_HEARTBEAT`, verified
  unused again today) — both are noted where they are rather than a full
  re-audit nobody asked for.
- **Phase in progress:** Phases 1–5 ✅ done. **A3 ✅ and A2 ✅** (2.20.0): quality_scale.yaml written,
  every entity platform tested. **2.21.0** was two field-reported bug fixes (continuous mode's
  ceiling ignoring a narrower preset list, PR #24; the options form dropping entity-selector picks
  on save, #26), **2.22.0** added the off-peak battery-floor chaining and the external
  charge-allowed sensor (#31), **2.23.0** added the off-peak sensor alternative to windows (#32),
  **2.23.1** was two more field-reported bug fixes (L1 current not reset when idle, #35; a
  misleading "invalid credentials" message on a transient session failure, #34), and **2.24.0**
  fixed the charge-start path treating tinytuya's bare ACK (`set_value` → `None`) as
  "Command rejected for DP 140" (#38, #39), stopped `switch.charging_session` flicking off then
  on right after a start on a DP-140-less charger (optimistic hold until the operating state
  agrees), serialised all charger I/O behind one lock so a command can no longer collide with
  the background poll on the single connection, and did **A8** (below): a surplus-knob change
  now applies in place instead of reloading the whole integration, made a one-off
  undecryptable poll fail quietly instead of throwing the reauth banner (#34), and
  stopped zeroing a live session's L1 readings on a charger with an unmapped DP 109
  string (#35, partial). None of these were roadmap phases. Remaining roadmap items: **phase 6** (B8 carbon intensity, B9
  daily forecast, B10 ✅ 2.26.0) and **phase 7** (B11 phase imbalance, B14 session receipt, B15
  vehicle subentries).
- **Next concrete action:** B8 (carbon intensity) and B9 (daily forecast)
  follow the same shape as B10 — `charge_planner.py` already accepts
  windows/booleans resolved by the caller, so each is a matter of deriving
  one from a sensor. `quality_scale.yaml` is now an internal checklist, not a
  tier claim (the manifest no longer declares one); it has no `todo` left
  (config-flow coverage is 100%).
- **Suite:** 1425 tests, 98% line coverage (measured; unreleased work). CI green on all four jobs; `ruff format --check` now
  enforced.
- **Hardware (2.24.0 pass, charger at 192.168.1.236, fw 1.9.7, no DP 140):**
  `async_set_charge_enabled(False/True)` round-trips — `WORKING → PAUSE/204`,
  then `→ IDLEINS → WORKING` — with the new DEBUG "assuming applied" line, no
  ERROR; ~3.5 s each (read-back short-circuit). A poll fired concurrently with a
  command returns cleanly (I/O lock). `async_reboot()` sent **one** DP 142
  command (bare ACK), charger back in ~10 s and auto-resumed. **DP 101 = 300
  starts/resumes a charge** on this unit (echoed, verified) — the start path for
  a DP-140-less model; DP 101 = 200 is ignored while a car is drawing (stop still
  needs DP 140 → false, or nothing on a unit without it — TBC on the 11 kW).
  The `switch.charging_session` flicker was reproduced (raw state sits on
  `IDLEINS` for a few seconds after a start) and is what the optimistic hold
  fixes. **Still to check on real HA:** the switch no longer flicks off after
  turn-on; `button.ready_to_charge` end to end.

---

## Phases

| Phase | Contents | Target | State |
|---|---|---|---|
| **1** | A1 decision layer + A2 partial + formatting | 2.14.0 | ✅ done |
| 2 | B3 traceability + B2 simulation + A6 leftovers | 2.15.0 | ✅ done (B2/B3; A6's DP constants still unused) |
| 3 | B5 proactive repairs (2.16.0) + A4 form sections + A5 entry migration (2.16.1) | 2.16.x | ✅ done |
| 4 | **B1 predictive pre-emption** + B6 adaptive polling + B7 Smart Life coexistence | 2.17.0 | ✅ done |
| 5 | B4 learned curve (2.18.0) + taper, B12 anomalies, B13 statistics (2.19.0) | 2.19.0 | ✅ done |
| 6 | B8 carbon intensity + B9 daily forecast + B10 Tempo/RTE (✅ 2.26.0) + A3 `quality_scale.yaml` | 2.19.0+ | ◐ B10 done, rest ⬜ |
| 7 | B11 phase imbalance + B14 session receipt + B15 vehicle subentries | on demand | ⬜ |

---

## Verified debt

| # | State | Finding |
|---|---|---|
| **A1** | ✅ 2.14.0 | The 2.5.0 refactor extracted the arithmetic but the orchestration kept growing: 1 197 → 1 425 lines, with `_async_evaluate_once` at 300 lines and 27 exit points. It had already cost the `force_charge_for` bug (2.13.1), guarded only by asserting on the method's *source text*. Now `charge_gates.py`: the order is a list, the timers are a passed-in `TimerState`, and one verdict per cycle. **300 → 31 lines; 25 duplicated exit blocks → 4.** |
| **A2** | ✅ 2.20.0 | Ten modules had no tests (~1 350 lines). Done: `surplus_profiles.py` (it rewrites the user's stored options — the riskiest of the set) and `number.py` (the current-write path). **Left:** `switch.py` 181, `select.py` 139, `entity.py` 121, `repairs.py` 110, `time.py` 98, `binary_sensor.py` 85, `button.py` 78, `discovery.py` 66. |
| **A3** | ✅ 2.20.0 | `manifest.json` declares `quality_scale: silver` but `quality_scale.yaml` is absent — the file Home Assistant checks the claim against. Writing it honestly (marking `todo`/`exempt`) reveals the gaps mechanically. **Since revised (unreleased):** the `quality_scale` key is gone from the manifest — a custom HACS integration is not graded, so a tier could not be verified — and the file is kept as an internal checklist. |
| **A4** | ✅ 2.16.1 | 30 options in one flat screen. HA has supported collapsible `section`s since 2024.6; the data-driven `_OPTIONS_FORM` only needs a `section` field on `_Opt`. |
| **A5** | ✅ 2.16.1 | `VERSION = 1` with no `async_migrate_entry`. Any change to `entry.data` would break existing installs with no net. |
| **A6** | ◐ 2.15.0 (partial) | `SERVICE_DRY_RUN_SURPLUS` declared in `const.py`, registered nowhere — it survived the 2.4.0 purge. Also `DP_DO_RESET`, `DP_EARCH_FREE_CFG`, `DP_HEARTBEAT`, declared and unused. Implement rather than delete the first (see B2). **The service half shipped in 2.15.0** (see B2) — registered, schema'd, documented in `services.yaml`. The three DP constants are still declared and unused (checked again 2026-09-14); no plan to implement them, kept as documentation per the original note. |
| **A7** | ✅ 2.14.0 | The previous roadmap described finished work. This file replaces it. |
| **A8** | ✅ 2.24.0 | `_async_update_listener` (`__init__.py`) reloaded the *entire* integration on any config-entry update, including runtime-only flags stored in options: `switch.surplus_mode`, every `number`/`select` option write. Each flipped every entity Unavailable for a couple of seconds, and the reload drops the charger's single connection — a `charge_session` write in that gap is lost (#36). Fixed: a change confined to `LIVE_APPLIABLE_OPTION_KEYS` (`const.py` — surplus mode, profile, SOC thresholds, start/stop W, discharge budget, ramp cooldowns) now calls the new `SolarSurplusController.async_apply_settings()`, which re-reads `_settings_from_entry`, rebinds the tracked-sensor listeners, re-syncs config problems and forces one evaluation. Anything else still reloads. The `set_surplus_profile` service writes only allowlisted keys, so it rides the fast path too; `profile_assistant` writes `CONF_CHARGER_PROFILE` (not allowlisted) and still reloads, correctly, since it rebuilds the client. |
| **A9** | ✅ Unreleased | `SolarSurplusController` kept its session (`_session_active`, energy, off-peak tally), force-charge and pause deadlines in memory only, dated with `monotonic()`. A restart or an options reload outside `LIVE_APPLIABLE_OPTION_KEYS` lost them: a pause stopped nothing (`only_stop_own_session`), `switch.force_charge` fell back to off, the departure deadline asked for the full target again. Fixed: `controller_state.py` (pure) converts deadlines to wall-clock only at the `Store` boundary; the controller restores them in `async_restore()`, saves with `async_delay_save` and on shutdown. Known limit: a car unplugged and replugged while HA was down is not detected; a restored session is dropped when the first read says no vehicle. `TimerState` (delays, cooldowns) is deliberately not persisted. |
| **A10** | ✅ Unreleased | On a charger that does not report DP 140, `is_charging` falls back to DP 109 == `WORKING`, so a plugged-in car that does not draw (asleep: a Stellantis e-CMP after a pause, measured on `depow_v2`) never reads as charging. Every cycle of a forced, tariff, cap-only or surplus charge then re-sent DP 140 = True with no bound, and every write makes the charger beep. Fixed: the first start of a series stamps `TimerState.start_requested_since`; after `FIXED_START_ANSWER_TIMEOUT_S` (90 s — a start answers in 3 s, 18 s after a reboot) the apply layer stops sending DP 140 = True and reports the new `vehicle_not_responding` instead of the decided reason (kept in the trace as `decided_reason`, as for the `failed_*` outcomes). On the surplus path the reason also replaces `start_delay_pending` while the series is expired: alternating the two re-entered the reason 333 times in 4 h of steady sun in a simulation, re-firing any automation on it. A steady reason does not bound reboots by itself (7 in 4 h with a 2 min cloud every 20 min), so the README automation also keeps a one-reboot toggle, cleared by `evcc_status` `C`, or `A` held 5 min, and a 30 min delay: without it, a simulated charger reading `A` for 6 min after each reboot was rebooted 8 times in 1 h. The cost is that a trigger falling inside the delay is dropped. Current writes still go out. The last start leaves the charger authorised, so a car that wakes on its own still charges. Rearmed by a charge seen, an unplug, a new forced charge, a write from the charge session switch (regulation may then override a manual stop during a forced charge, as it did before; having the stop cancel the order would be a separate behaviour change), the reboot / ready-to-charge buttons, and by `FIXED_START_SERIES_GAP_S` (600 s) without a start wanted or its delay being served — not by a single idle verdict, since the surplus path alternates a start with the start delay and a surplus hovering at its threshold would never time out. The gap must exceed the slowest poll (300 s). **Not covered:** a charger outage shorter than the gap does not rearm; whether the charger comes back still authorised is unverified. Not persisted (a restart opens a new 90 s series). **Known limit:** a charger that reports DP 140 = True while the car sleeps reads as charging, never re-sends and never sees the reason; no such case is known. |
| — | ✅ 2.14.0 | Formatting was never enforced: 35 of 49 files had drifted, including stray 8/16/20-space indents in the surplus controller. `ruff format --check .` is now part of CI. |

---

## Proposals

| # | State | Proposal |
|---|---|---|
| **B1** ⭐⭐ | ✅ 2.17.0 | **Predictive pre-emption of the inverter cap.** 2.13.1 documented an honest limit: a cap is only as fast as its sensor, and a hob is +2 kW in under a second. But HA often knows *before* the meter — a hob switch, a smart plug turning on. Let the user name entities that announce a large load, with a wattage to reserve for each, and reduce the car immediately on the state change rather than on the measurement. Turns a physical limit into a solvable problem; nothing in the HA ecosystem does it. |
| **B2** ⭐⭐ | ✅ 2.15.0 | **Simulation and replay.** Implement `dry_run_surplus` (A6): "given these sensor values, what would regulation do?", answered without writing to the charger. Shipped as the `dry_run_surplus` service (`__init__.py::_handle_dry_run_surplus`, calling `SolarSurplusController.async_dry_run()`), documented in `services.yaml`. The recording-mode-for-offline-replay half was not built and is not currently planned. |
| **B3** ⭐⭐ | ✅ 2.15.0 | **Decision traceability.** 39 reasons exist; the user sees one, last, untranslated (`load_limit_no_headroom`). Add a structured trace attribute — which gates ran, which one bound, with values — and translate the reasons. Shipped: `Verdict.consulted`/`decided_by` (`charge_gates.py`) feed `_record_decision_trace` (`solar_surplus.py`), exposed as `sensor.surplus_last_decision_reason`'s attributes; all 50 `DecisionReason` values have en/fr translations in `strings.json`/`translations/*.json` (verified complete 2026-10-21) via the sensor's `device_class: enum` + `options`. | **Fixed (unreleased):** a refused `SET_CURRENT` write kept the decided reason on the sensor; `_async_apply` now reports the new `failed_set_current` and the trace keeps `decided_reason`.
| **B4** ⭐⭐ | ✅ 2.18.0 | **Learned charge curve.** `_estimate_charge_power_kw` is deliberately pessimistic for want of anything better, so departure deadlines start charges too early. Session history (2.10.0) already stores duration, energy and power: derive the vehicle's real curve, taper included, per vehicle. No new data collection. |
| **B5** ⭐ | ✅ 2.16.0 | **Proactive config repairs.** `repairs.py` exists. Detect the silent misconfigurations: an **inverted grid sensor sign** (detectable by correlation — car power up while the meter goes down), an inverter cap with no total-load sensor (protection inert), a price of 0 with the cost sensor enabled, a malformed off-peak window (skipped by design, invisibly), a departure time with no energy target. Each currently produces a user convinced the feature is broken. |
| **B6** ⭐ | ✅ 2.17.0 | **Adaptive polling.** One local connection, polled every 30 s whether charging or asleep. Fast while charging (10 s, where regulation needs it), slow at rest, suspended in `SLEEP`. Less contention with the Smart Life app; `update_interval` is already adjustable at runtime. |
| **B7** ⭐ | ✅ 2.17.0 | **Explicit Smart Life coexistence.** A switch or service that *releases* the local socket for N minutes so the phone app can be used, then resumes on its own. Today the only way is disabling the whole integration. | **Fixed (unreleased):** after the loan (expiry or early resume) the closed client was never rebuilt, so polling failed until a reload; the coordinator now reconnects, not `async_close`, so a write during the loan cannot retake the slot.
| **B8** | ⬜ | **Carbon-intensity charging.** Charge on the cleanest hours, not only the cheapest, from an electricitymaps/CO2 Signal sensor. `charge_planner.py` already takes windows; derive them from a sensor. |
| **B9** | ⬜ | **Daily-forecast planning.** The solar forecast is only an anti-drop guard (500 W). A day-ahead view can decide *when* to charge: wait for the production peak, or charge early if the afternoon looks cloudy. |
| **B10** | ✅ 2.26.0 | **Critical peak pricing (Tempo / RTE and beyond).** Configurable off-peak windows cover the common case, but Tempo's red days change everything: peak-hour price becomes prohibitive. Shipped as a generic boolean **Critical peak sensor** option, not a Tempo-specific parser (rejected in review — other users have other tariff schemes/integrations): when on during peak hours, it suppresses the departure-deadline override in `charge_planner.py::plan_charge()` (new `ChargeWindow.CRITICAL_PEAK`). The user templates their own colour/price sensor into the boolean; README has a worked `hekmon/rtetempo` example. |
| **B11** | ⬜ | **Phase-imbalance detection.** L1/L2/L3 are already decoded. A persistent imbalance on a three-phase charger points at wiring or the vehicle. Nobody exposes it; an installer would value it. |
| **B12** | ✅ 2.19.0 | **Session anomalies.** From the stored history: "this session charged far slower than usual" (degrading contactor or cable), "three interrupted sessions in a row", "energy delivered falling at equal current". Predictive maintenance from data already on disk. |
| **B13** | ✅ 2.19.0 | **Per-vehicle long-term statistics.** The per-vehicle sensors are `total_increasing` but do not land properly in the Energy dashboard. `async_add_external_statistics` would give a correct per-car history, retroactively included. |
| **B14** | ⬜ | **Session receipt.** End-of-charge notification or markdown entity: energy, duration, off-peak/peak split, estimated cost, vehicle. Every field exists since 2.10.0. Useful for expense claims or splitting a bill between flatmates. |
| **B15** | ⬜ | **Vehicle subentries.** `ConfigSubentryFlow` (HA 2025+): one vehicle = one subentry with its capacity, minimum current and learned curve (B4). Replaces the comma-separated `vehicles` list, which cannot carry per-car settings. |

---

## Conduct rules

Carried over from the previous effort, because they worked:

- `pytest` green and `ruff check` + `ruff format --check` clean before every commit.
- No batch ships without a test on what it introduced.
- This file updated **in the same commit** as the work it describes.
- One release per phase, with notes explaining the *why* and not only the *what*.
- Commits carry **no** `Co-Authored-By` trailer.
- Anything not validated on hardware is announced as such — in the release notes
  and in replies to reporters.

## What phase 1 proved about method

Writing the characterisation net **before** refactoring found two real defects in
code that had shipped several releases earlier, and neither would have surfaced
from a bug report because the only symptom was "charging slower than expected":

- a protection reduction wrote twice and left the car at 7 A under a 15 A cap;
- `force_charge_for` under a cap produced the *slowest* rate instead of the fastest.

Both were fixed in **2.13.3**, separately from the refactor, so the refactor could
be verified against a green net rather than a moving target. Worth repeating for
any future work on the same path.
