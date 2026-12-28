# Changelog

Notable changes per release. Full notes, with the reasoning behind each choice,
are on the [releases page](https://github.com/lachand/EV_charger/releases).

The 2.x line was published as pre-releases while it stabilised, which meant HACS
installed 1.0.4 on the stable channel. **From 2.11.1 onward, releases are
published normally** and HACS offers them without enabling beta versions.

## 2.29.1-beta5

Pre-release: HACS offers it only with beta versions enabled. No entity, option or default changes.

- **The diagnostics and the profile assistant carry the charger's Tuya Thing Model (#170).** With
  Tuya cloud credentials stored (set up with *Fetch credentials from Tuya Cloud*, or filled in the
  reconfigure form), the diagnostics download and the `profile_assistant` report get a
  `thing_model` section: every data point with its code, type, range and access, and a comparison
  with what the charger reports (DPs it sends that the model does not describe, DPs the model
  describes that it never sends, values outside the model's range). A device report no longer needs
  the model copied by hand from the Tuya API Explorer. Read-only, 30 s at most, and a failure is
  written in the section instead of breaking the download. Checked against the live API on a depow
  charger.
- **Documentation:** how to get the model by hand (README, optional field in the device report
  form), and what a test of writing DP 188 on an idle charger showed: one fresh DP 102 right after
  the charger wakes, nothing that keeps the readings live (ROADMAP).

## 2.29.1-beta4

Pre-release: HACS offers it only with beta versions enabled. No entity is added, removed or
renamed. **One default changes:** on a charger that does not report DP 140 the start command is
no longer re-sent after 90 s without a charge (#165); see *Upgrading from 2.29.0* in the README.
Two opt-in options are new, and are off until you set them.

- **A charger that is off no longer delays Home Assistant's startup (#163).** The setup waited for
  the charger's first answer, and a charger that is off costs a failed read, a network scan and a
  second read: 18 s on one report. The setup now waits at most 5 s, then goes on with the entities
  unavailable while the recovery finishes behind it. A host or key found meanwhile is saved when it
  does, which reloads the entry once. A refused key is still reported at once when the answer comes
  in time, and by the coordinator otherwise.
- **A charger that does not report DP 140 no longer beeps every few seconds with a car plugged in
  and idle (#165).** Such a charger shows a charge only once the car draws current, so the start
  command was written again every cycle (every ~8 s on a depow_v2 7.4 kW), and each write beeps.
  The guard of the option *Stop re-sending the start command to a car that does not answer* (#105)
  is now **on by default for a charger that does not report DP 140**: the start goes out for 90 s at
  most, then the decision reason reads `vehicle_not_responding`. A value you have saved always wins
  (untick the option to get the old behaviour back); chargers that report DP 140 are unchanged.

**Opt-in, nothing changes unless you set them.** Two options for a charger whose Wi-Fi module serves
a cache of its readings (about every 10 minutes: #35, #118; the reason the current climbs, then sits
at a plateau). Both are under *Charger and polling*, take effect without a reload, and are described
in the README under *Readings that stay frozen*.

- **Charger power sensor (`ev_power_sensor_entity_id`).** A power sensor on the charger's own line
  (a Shelly, say; W or kW), read live by the surplus regulation, the load-balancing and inverter
  caps and the running session energy in place of the charger's figure. An unavailable sensor falls
  back to the charger's reading, it never counts as zero. The README already pointed to an external
  meter as the workaround; this is the option that uses it.
- **Use the setpoint's power when the readings stay frozen (`stale_readings_use_setpoint_s`, off
  by default).** While the car charges and none of the charger's readings has moved for that many
  seconds (60 to 3600, 180 to start), the surplus regulation takes setpoint x line voltage (x 3 on a
  three-phase installation) as the car's draw. It is an **upper bound**: a car that draws less makes
  the surplus look larger than it is. The protection caps never use it, and the line sensor wins
  when both are set.
- **`readings_stale` on the connection health sensor** (and in the diagnostics): `true` while a
  charge is running and the readings have not moved for 3 minutes, whatever the options say.
- **README: every opt-in option in one place.** A new section *Opt-in options at a glance* lists the
  switches, with what each changes and what to know before turning it on, and the features that
  start when you set a sensor or a number.

## 2.29.1-beta3

Pre-release: HACS offers it only with beta versions enabled. No entity is added, removed or
renamed.

- **No start is written while the charger reports no car (#159, thanks to BTexier).** On a qccdz_v1
  (Depow 3.7 kW) a start written with the socket empty was kept by the charger, which then ignored it
  once the car was plugged in. The integration read that stale order as a running charge and never
  sent the start again: an off-peak window or a forced charge that began before the car arrived
  never started. The start is now held while the charger reports `idle` (no car) and goes out on the
  first cycle after the car is plugged in. A sleeping charger, or one without a status, is not held.
  The decision reason is `waiting_for_vehicle`.
- **A finished session is logged with the price it was metered at, also when the charger resets
  its counter in the same poll (#160).** On a depow_v2 the live session counter drops to 0 in the
  poll that publishes the finished session. The meter was cleared first, so the session was logged
  as `estimated`: split by the fixed off-peak windows and priced at the rate in force at the end of
  the session, instead of what each kWh cost when it was drawn. The meter is now read before that
  poll clears it.

## 2.29.1-beta2

Pre-release: HACS offers it only with beta versions enabled. No entity is added, removed or
renamed. One behaviour changes: a charger that is off when Home Assistant starts no longer leaves
the integration "retrying" in Settings; it loads, with its entities unavailable, until the charger
answers.

- **A charger that is switched off no longer keeps the integration from loading (#143).** Until now
  the entry waited for Home Assistant's own retry, which spaces its attempts out to 10 minutes, so a
  charger that powered up was found minutes later. The entry now loads at once with its entities
  unavailable and the integration asks the charger again itself (every 30 s, then every minute, then
  every two minutes while it stays silent). The entities a charger lacks are still removed, on its
  first answer. A key that is refused is still reported right away. The "Charger returned an error
  payload" line is logged once per run of failures instead of on every poll.
- The documentation said Home Assistant retries a charger that is switched off every 80 s at most.
  On recent versions the delay grows to 10 minutes (measured on 2026.12), so the `reconnect` action
  and the DHCP wake-up matter more than that figure suggested (#143).
- A charger whose `local_key` was rotated by a re-pairing now asks for the new key. While the
  integration was still retrying its setup, every retry started the failure count over, so the
  "Reconfigure" request never came and the charger stayed in "retrying" for good. The count now
  survives the retries.
- The form that asks for the new key can read it from the Tuya Cloud: give the Access ID and Access
  Secret instead of the key (cloud access saved at setup is reused when you leave them empty).
  **Reconfigure** takes the same optional fields, so a charger set up without cloud access can
  get them before it needs them.
- `tools/capture_dps.py` has a `--refresh-dps 1-30,100-130` option: it asks the charger to
  refresh any data points before each read (until now only DP 102, 106 and 109). For a charger
  whose app shows values that no read contains, such as the Andalung (#139).

## 2.29.1-beta1

Pre-release: HACS offers it only with beta versions enabled. One new entity (`sensor.total_cost`,
enabled, unavailable until a price is set); nothing is removed or renamed.

- **A `reconnect` action connects a charger that has just powered up (#143).** A charger that
  is switched off when idle leaves its entry waiting for Home Assistant's next retry, which is
  at most 80 s away (the earlier note that said "minutes" was wrong). The DHCP wake-up added in
  2.29.0 does not reach Home Assistant when the charger is on another VLAN, so
  `tuya_ev_charger.reconnect` does the same thing on demand: it reloads an entry that is
  waiting for its charger, or polls a loaded one whose last poll failed, and does nothing when
  the charger is already connected. Call it from an automation that watches the charger's power
  line, instead of reloading or disabling the integration. It works for an entry that is not
  loaded yet, which the other actions cannot reach.
- **An optional estimated power for a charger that reports none (#139).** An Andalung
  (`afyeev_v1` layout) has no voltage, no current and a power datapoint that stayed at 0 while
  the car drew 10 A; the Tuya cloud's own specification lists none of them either. The new
  option *Estimate the power from the current setpoint* (off by default) gives a charging
  charger the setpoint times 230 V (times the installation's phases) instead of 0, and the
  power sensors carry `estimated: true`. A power the charger does report is kept. It is an
  upper bound, not a measurement. The Andalung is in the compatibility table, and its capture
  is part of the real-device test corpus.
- **New sensor: Total charging cost** (`sensor.total_cost`). A cost that only
  grows (closed sessions plus the running one), for a `utility_meter` or the
  Energy dashboard. *Current session cost* returns to 0 when a session is logged
  and, on an AFYEEV charger whose counter moves in steps, the last step of a
  session arrives on the same poll as its end: a monthly meter fed by the
  current cost missed it (#110). It counts from the version that adds it.
- AFYEEV: a stop sent from Home Assistant that the charger never followed no
  longer makes the car's own end of a later session read *paused* (and keep the
  last session cost back): the stop is forgotten after three minutes without an
  end (#110).
- The "Unable to start the charging session" message now says that a charger
  in *waiting* does not start while the car is not asking for current (#110).

## 2.29.0

Thirteen pre-releases rolled into one stable version: new profiles and fixes for
chargers people reported (Feyree, Kolanky, AFYEEV), a *Maximum current (comfort)* number, a
second look at what a charger answers when it is half asleep, and a real-device test corpus so
that an update cannot silently drop an entity. Each pre-release below has the detail and the
reasoning.

**Read before upgrading from 2.28.0** (the same list is in the README, *Upgrading from 2.28.0*):

- **Nothing is removed or renamed.** Entity ids, unique ids and history are kept; a test now
  checks it on every charger we have a capture of. Restart Home Assistant after the update:
  `tinytuya` is now required at 1.21.1 or newer.
- **Two entities are new.** `number.maximum_current_comfort` (*Maximum current (comfort)*) is
  enabled on every charger; left at its maximum it changes nothing. `sensor.energy_total`
  (lifetime energy) is enabled on chargers that report it (AFYEEV) and disabled on the rest.
  Both show up in dashboards that list every entity of the device.
- **Some readings change value.** On a dé 11 kW three-phase `qccdz_v1`, `power_total` was a
  third of the real power and is now the real one (#115). A Solcast-style forecast sensor in
  kWh was read a thousand times too low and is now right, which changes how much the surplus
  mode trusts the forecast. A Kolanky's voltage and power were wrong (#136). Check automations
  and templates that compensated for the old values.
- **The regulation behaves differently in two places.** After every increase of the current,
  the load-balancing and inverter caps ignore the lagging power reading for 90 s instead of
  cutting the new current straight back (#118, #99). A write the charger acknowledged but did
  not apply is sent once more before an error is raised (#118).
- **A depow whose status DP is missing** now reads its status from DP 101 instead of
  `unknown`, and a protection code reads as an alarm with its `code` and `reason` (#113).
- **An AFYEEV session ended by the car** now reads *charged* and gets its cost; only a stop sent
  by the integration reads *paused* (#110).
- **Not in this release:** loading the entry while the charger is off at startup (#143). Only
  the DHCP wake-up shipped, which covers a charger that powers up with a known MAC.
- Everything new that could change behaviour is **off by default**: the options *Hold the
  charging current from the battery*, *Start at the highest allowed current*, *Believe the
  energy counter over a charger that says it is not charging* and *Stop re-sending the start
  command to a car that does not answer*.

What is new:

- **Chargers.** `feyree_v1` (#98) and `afyeev_v1` (#110) profiles; the Kolanky F4-11KWAPP5M
  reads its voltage, total power and maximum current right (#136); the profile is detected when a
  charger is added (#115) and a profile that decodes nothing raises a repair with a one-click
  switch; `qccdz_v1` exposes the plug-in action (#109) and its three-phase total power; depow
  status fallback and alarm reasons (#113).
- **Regulation.** *Maximum current (comfort)* (#137); a raised current is no longer cut by the
  lagging power reading (#99, #118); a write the charger drops is sent again (#118); the charge
  curve learns every charge; forecast sensors in Wh or kWh.
- **Resilience.** A partial read no longer blanks the readings (#110); a charger that powers up
  is connected as soon as it asks for an address (#143); a session that ended while Home Assistant
  was down is logged (#106); `readings_unchanged_for_s` on the connection health sensor, and
  `tools/capture_dps.py` to record what a charger does.
- **Replacing a charger** keeps its entities, history and automations (#127).
- **Tests and docs.** `tests_ha/` runs the integration on a real Home Assistant, with a corpus of
  real chargers (`tests_ha/devices/`) and a snapshot of the entities they create. The README has
  an install, update and upgrade section, and the compatibility table is generated from
  `docs/compatible-chargers.json`.

## 2.29.0-beta13

Pre-release: HACS offers it only with beta versions enabled.

- **The current number entities load on a Kolanky again (#136).** Its DP 113 reads
  `"0_Max16A"` and the figure before `Max` was taken as the limit, so the charger's maximum
  was 0 A, no current was left to offer, and `number.current_setpoint` and the new
  *Maximum current (comfort)* number both failed to load (`min()` of an empty range). The
  limit is now the figure after `Max`, and a hardware limit of zero or less is treated as
  unknown everywhere (`allowed_currents`), so no charger can end up with an empty range.
  The setpoint had never loaded on this charger; beta12 added a second entity that fails
  the same way.
- **A partial read no longer blanks the readings (#110).** An AFYEEV poll answered with
  almost no data points turned the status, the energies and the setpoint to `unknown` and
  the temperature to 0 for one poll. A read that lacks the state data point right after one
  that had it is now completed from the last complete read, for at most three polls in a row.
- **A charger that powers up is connected at once (#143).** A charger that is switched off
  when idle left its entry waiting for Home Assistant's next retry, which can be minutes away.
  Its DHCP request, the first sign of life, now reloads a waiting entry, or
  refreshes a loaded one whose charger stopped answering. No automation needed; it works for a
  charger whose MAC the integration has learned.
- **Tests:** a corpus of real chargers (`tests_ha/devices/`, one JSON per reported charger)
  is loaded on a real Home Assistant, which checks that the entry loads, that nothing logs an
  error, that the current numbers have a valid range, and that no entity an earlier version
  created has disappeared (`tests_ha/snapshots/entities.json`). The range of offered currents
  is checked on a grid of odd values (zero, negative, absurd, missing).

## 2.29.0-beta12

- **Kolanky F4-11KWAPP5M on `feyree_v1`: voltage and power are right (#136).** This 400 V
  three-phase box reports its voltage in whole volts (DP 102 = 392) where the Feyree reads tenths
  (2360 for 236 V), so it showed 39.2 V; a voltage below 1000 is now taken as whole volts. It
  also reports a single phase's voltage and current, so V x A gave 0.22 kW for a 3.8 kW draw:
  when fewer than three phases report, the total power is the charger's own reading (DP 109).
  Three-phase Feyree boxes that report all phases are unchanged.
- **A *Maximum current (comfort)* number entity (#137).** A runtime ceiling under the circuit
  rating, for a slower overnight charge or room for other heavy loads, without opening the
  options flow and without switching the regulation off. It ranges from the charger's lowest
  current to the circuit rating (`max_charge_current_a`, still set in the options flow and
  never raised by it), is kept across restarts, and bounds `number.charge_current`, the surplus
  and protection regulation and `force_charge_for`. Lowering it during a charge brings the
  running current down to it. Changing it does not reload the integration.

## 2.29.0-beta11

Pre-release: HACS offers it only with beta versions enabled.

- **A raised current is no longer cut by the lagging power reading (#118).** The load-balancing
  and inverter caps remove the car's draw from a meter that already includes it, using the
  charger's own power reading (DP 102, refreshed about once a minute). After a charge start the
  commanded power already stood in for that reading for 90 s; a ramp step was not covered, so
  after a +1 A write the meter showed the new current while the reading still showed the old
  one, the house load was over-estimated by the difference, the cap fell below the setpoint and
  the current was written straight down, often to the minimum, then ramped again. Every increase
  of the setpoint now opens the same 90 s window. The result still never goes above the setpoint
  in force, and a real overload still reduces the current.

## 2.29.0-beta10

Pre-release: HACS offers it only with beta versions enabled.

- **An AFYEEV session ended by the car now closes, and gets its cost (#110).** The charger
  switches DP 18 off itself whenever a session ends, so `charger_end` with DP 18 off could not
  mean "stopped by the integration": the car's own end of charge read as paused, the session
  stayed open and "Last session cost" stayed unavailable. `charger_end` now reads as charged,
  except right after a stop the integration sent itself, which still reads as paused and keeps
  the session open (surplus stop/restart cycles are not logged as many sessions). A stop from
  the Tuya app reads as charged and closes the session.
- **AFYEEV notes in the compatibility table:** the lifetime energy (DP 1) moves in steps about
  every half hour, DP 25 resets to 0 about six hours after the end, and the app's delayed
  charging (DP 14 `charge_delay`, DP 28) is not written by the integration.

## 2.29.0-beta9

Pre-release: HACS offers it only with beta versions enabled.

- **A write the charger acknowledged but did not apply is sent once more (#118).** A charger
  that has been asleep for hours acknowledges the first write, wakes up (it pushes its state)
  and drops the value: the debug log showed `150: 10` on all eight read-backs after a
  `DP150=6` write, and only the user's second attempt went through. The integration now sends
  the same write a second time before reporting "not reflected". A refused write (an error
  from the charger) is still not repeated.
- **Two more experiments in `tools/capture_dps.py` (#118).** `--write-188-every SECONDS` and
  `--write-150-same-every SECONDS` repeat a harmless write (the "Refresh" DP 188, or the current
  setpoint written back with its own value) and end with how many refreshes were followed by a
  change in DP 102, 106 or 109. One sample suggested that a write makes the module report once;
  this tells whether it does every time.
- **Replacing a charger keeps its entities, history and automations (#127).** Reconfigure
  already let you enter a new device id, but every entity id was built from it, so a warranty
  swap created a second set of entities and orphaned the first. The entities are now keyed on an
  identity saved on the entry (the device id it has today, so nothing is renamed on an existing
  install), which a later Reconfigure leaves alone. Reconfigure also forgets the replaced unit's
  MAC, and refuses a device id that another charger already uses.

## 2.29.0-beta8

Pre-release: HACS offers it only with beta versions enabled.

- **The connection health sensor says how long the readings have been unchanged.** A new
  `readings_unchanged_for_s` attribute (also in the diagnostics) counts the seconds since the
  voltage, temperature or session counters last moved. A charger whose module serves cached
  values (#35, #118) answers every poll with the same numbers; a long value while it is not
  charging shows that without a capture.
- **Two optional experiments in `tools/capture_dps.py` (#118).** `--updatedps` asks the module
  to refresh DP 102, 106 and 109 before each read, and `--write-188` writes DP 188 once (the
  "Refresh" button of tuya-local). Run with no car charging, they show whether a charger that
  looks frozen at rest can be made to refresh on demand. Nothing else is written.
- **#118 in the compatibility table:** while charging, DP 102 is live (it changes every 60 s on a
  direct read); at rest the module refreshes rarely, probably serving cached values.

## 2.29.0-beta7

Pre-release: HACS offers it only with beta versions enabled.

- **A depow protection is an alarm even without DP 104 (#113).** DEPOW's own file carries
  the protection codes (400 overcurrent, 504 control pilot fault, and so on) on DP 101 and
  lists no other alarm DP. A charger that reports a protection only there now gets an alarm
  with its `code` and `reason`; DP 104 still wins when it is present. A normal state is never
  an alarm.
- **The depow data-point map** (`docs/depow-dp-map.md`) now records what DEPOW's file confirms
  (DP 101 carries the protection codes, DP 156 is the ground-free mode) and what it does not
  settle (the labels of DP 141 and 142 do not match how the restart button uses DP 142).

## 2.29.0-beta6

Pre-release: HACS offers it only with beta versions enabled.

- **A depow status when DP 109 is missing (#113).** Some firmwares leave the state
  string (DP 109) out of a read, and the status then showed `unknown`. DP 101 carries
  the same state as a number, so it is used instead: sleep, plugged in, finished,
  scheduled, paused, charging, fault. DP 109 still wins when it is there.
- **The alarm sensor tells what the code means.** With DEPOW's table, the alarm gains
  `code` and `reason` attributes (400 `overcurrent_protection`, 504 `control_pilot_fault`,
  and so on). A code the table does not list has no reason.
- **The last alarm is kept.** The alarm DP drops out of a read once the charger stops
  reporting it, so the sensor went back to unknown and a night-time alarm was gone by
  morning. The sensor now keeps `last_alarm`, `last_code`, `last_reason` and
  `last_alarm_seen_at`, across restarts.
- **A depow data-point map** in `docs/depow-dp-map.md`: what each DP is, with its
  source and how sure we are.

## 2.29.0-beta5

Pre-release: HACS offers it only with beta versions enabled.

- **The car charge curve now learns every charge.** It was only fed while the solar
  surplus controller had started the charge itself, so a charge started from the
  switch, the charger's button or its schedule taught it nothing and the sensor
  stayed `unknown`. It is now fed from the charger's own session energy counter on
  every poll. Profiles that report no live session energy (qccdz, AFYEEV) still
  learn nothing. A bucket needs three readings above 0.3 kW per 2 kWh delivered, so
  the curve appears after a charge of a few kWh.

## 2.29.0-beta4

Pre-release: HACS offers it only with beta versions enabled.

- **`afyeev_v1` charger profile (#110).** AFYEEV single-phase chargers, firmware 2.0.0:
  status from DP 3 (Tuya's standard `charger_*` vocabulary), start/stop on DP 18,
  setpoint on DP 4, temperature on DP 24, faults on DP 10, and power on DP 9, which
  is a whole number of kW (the integer part), so the power reading is coarse and
  there is no voltage, current or per-phase value. The charger only updates its
  session energy when a session ends, so the session is rebuilt from the lifetime
  energy counter (DP 1): its cost and its log entry appear at the end, and a stop
  through DP 18 reads as paused rather than ending the session. The profile
  assistant recognises the layout. Based on a capture taken while charging; not
  confirmed on other units.
- **A total energy sensor for chargers with a lifetime counter.** `sensor.energy_total`
  (kWh, `total_increasing`) reads the AFYEEV's DP 1, which never resets: the better
  source for the Energy dashboard, since that charger's session counter only moves when
  a session ends. Created disabled on chargers that report no lifetime counter.
- **One-click repair for a wrong profile.** When the charger answers but the selected
  profile decodes nothing and a built-in profile fits, the repair notice offers to
  switch to it instead of asking to run the assistant.
- **The charger profile is detected when a charger is added.** If the form was left
  on the default `depow_v2` and the charger's data points belong to another
  built-in layout (`qccdz_v1`, `feyree_v1`, `afyeev_v1`), that profile is used instead of one that
  decodes nothing (#115). A profile chosen on purpose is never overridden.
- **The profile assistant proposes a mapping.** `proposed_mapping` in its report is a
  draft `charger_profile_json` for a renumbered DP 102 layout, or, for scalar DPs no
  decoder reads, the DPs that look like the status, setpoint and on/off flag, as
  evidence for a device report. Nothing is applied automatically.
- **The profile assistant recognises a working `depow_v2` charger whose status read has
  no DP 140.** That DP is write-only on some firmwares (seen on 2.9.3, #118), and the
  assistant used to answer `generic_v1` for them.
- **The diagnostics download includes the profile assistant's report** (suggested
  profile, proposed mapping).
- **A forecast sensor in Wh or kWh is read correctly.** Solcast's next-hour forecast is
  an energy: Wh over one hour is W, and kWh was read a thousand times too low.
- **Development:** `tools/ci.sh` replays the CI locally on Python 3.13 (the interpreter
  decides which Home Assistant mypy checks against). A new suite, `tests_ha/`, runs the
  config flow, setup, repairs and diagnostics on a real Home Assistant
  (pytest-homeassistant-custom-component), with its own CI job; `tests/` keeps its stubs.
  The compatibility tables are rendered from `docs/compatible-chargers.json`.
- **README:** the compatibility list is now a table with a status per charger, what
  works, its limits and the issues about it.

## 2.29.0-beta3

Pre-release: HACS offers it only with beta versions enabled.

- **Two experimental options, off by default (#105, #107, thanks @gaetanars).**
  Both change how every `depow_v2` charger behaves and have not been validated on
  hardware, so they ship disabled and nothing changes unless they are turned on.
  - *Stop re-sending the start command to a car that does not answer* (#105): on a
    charger without DP 140, a sleeping car never reads as charging and the start was
    re-sent every cycle, beeping each time. On, it stops after 90 s and the decision
    reason reads `vehicle_not_responding`. Applied live.
  - *Believe the energy counter over a charger that says it is not charging* (#107):
    after a reboot a charger was seen reporting "plugged in" while the car charged.
    On, status, charge switch, current and power follow the energy counter once it
    has risen twice, with a warning in the log. A charge that ends in the same state
    can read as charging for up to 10 minutes. Applies to `depow_v2` and
    `generic_v1`; changing it reloads the integration.
- **`tools/capture_dps.py`:** records how a charger's data points change over time,
  to see which DP moves for each action and whether the charger refreshes at all.

## 2.29.0-beta2

Pre-release: HACS offers it only with beta versions enabled.

- **`qccdz_v1`: three-phase units report their real power (#115).** On a dé 11 kW
  (firmware 2.1.27-EU) DP 48 is the whole charger's power while DP 49/50 describe
  one phase, so `total_power` showed a third of the charge and L2/L3 stayed
  unknown. When DP 48 matches three times L1's voltage x current (within 8 %), the
  total is DP 48's and L2/L3 mirror L1. Single-phase units are unaffected.
- **A profile that decodes nothing is now reported (#115, #110).** If the charger
  answers for six polls in a row and the profile yields no state, no phase and no
  voltage, a `profile_mismatch` repair and a warning point at the
  `profile_assistant` action. Cleared as soon as something decodes.
- **A session that ended while Home Assistant was down is logged (#106).** If the
  restored session meter held energy at the first poll after a restart or reload,
  the charger's new DP 105 is now logged as a session instead of being noted and
  skipped, which left "Last session cost" on the previous session.
- **`qccdz_v1`: plug-in action (#109, thanks @BTexier).** DP 36 `auto_start_enabled`
  is exposed as the plug-in action select (`charge` / `idle`), so a car no longer
  starts a charge of a couple of seconds on plug-in outside the charging window.
- **New option: start at the highest allowed current (#108, thanks @rschobben).**
  With "Regulate on the protection limits alone" on and surplus mode off, a charge
  starts at the highest current the protection limits allow instead of ramping up
  from the minimum. Off by default.
- **Dependencies:** `tinytuya>=1.21.1` (runtime and tests), ruff 0.17.6.

## 2.29.0-beta1

Pre-release: HACS offers it only with beta versions enabled.

- **A just-started charge is no longer cut by the house-power limit (#99, #100).**
  With `max_house_power_w` set, a session was stopped ~50 s after starting with
  `load_limit_no_headroom`, restarted a minute later, in a loop: the car's power
  was not yet in DP 102 (refreshed about once a minute on `depow_v2`) while the
  grid meter already counted it. For a 90 s window after a watched charge start,
  the commanded power (`current_target × line_voltage × phases`) stands in for
  the lagging reading in both protection caps, bounded so the estimate keeps the
  current setpoint but never grants more.
- **`feyree_v1` charger profile (#98, #101).** Native support for Feyree portable
  chargers (Tuya product id `ebdm8ax35pgodi2s`): per-phase voltage/current
  (DP 102-107) with power derived from V × A, session energy (DP 112),
  temperature (DP 110), max current string (DP 113), setpoint (DP 114), DP 101
  status strings, DP 124 start/stop command enum, DP 10 fault bitmap. The profile
  assistant recognises the layout.
- **New option `surplus_hold_from_battery` (#50, #102).** Off by default. While
  the house battery is above its low threshold, a *running* charge is held at the
  highest current the protection caps allow — bounded by the net-discharge budget
  when a sensor is configured — instead of following the grid meter, for inverters
  that do not zero the meter while discharging. It never starts a charge by
  itself; a repair issue fires when the option is on without a battery SOC sensor.
- **Docs:** the dé Wallbox 7.4 kW V2 (`deWB07B07BAU`) is listed in the
  Compatibility section with its telemetry limitation (metrics DP refreshed about
  every 10 minutes unless the Tuya app is open, #35) and the external-meter
  workaround for live readings and surplus regulation.
- **Dependencies:** pytest 9.2, ruff 0.17.3, pillow 13.0 (#92, #93, #94).

## 2.28.0

Session costing, reworked: four contributions from @BTexier, reviewed and
integrated together, which build on each other. Also clearer labels for the two
protection limits, from @tiiiit74.

**Read before upgrading:**

- The attributes `off_peak_minutes` and `peak_minutes` of `sensor.last_session_cost`
  are replaced by `off_peak_kwh` and `peak_kwh`. Update any template that read them.
  Sessions logged before 2.28 keep their minutes in the log and show no tariff energy.
- Both cost sensors are now monetary, in the currency set in Home Assistant's
  general settings. Home Assistant may offer to fix the unit of their statistics.
- Session costs are lower or different for some users: the cost is now metered as
  the energy flows, not apportioned by the session's wall-clock window (see below).

- **A session is priced as the energy flows, at the rate in force (#77, #88).**
  The old tally was cleared on every charge start, not on every plug-in: a Tempo
  night that charges off-peak, waits with the car full, then tops up a few minutes
  after 06:00 was priced entirely at the peak rate (1.9964 and 2.5852 EUR instead
  of about 1.69 and 2.13 EUR). A new `SessionMeter` takes, on every poll and for
  every profile, the increase of the charger's own session counter and prices it
  at the current rate: the price sensor, or the fixed off-peak or peak price from
  the off-peak sensor or windows. A pause or restart changes nothing, the tally
  survives a Home Assistant restart, and the record keeps `off_peak_kwh` and
  `peak_kwh`. A session the meter never saw, or only partly saw, is reconstructed
  as before and flagged `estimated: true`. New **Current session cost** sensor. The
  surplus controller's own off-peak and price tallies are gone.
- **A session caught mid-charge by a restart is logged (#87).** On qccdz the result
  (DP 105) only exists once the car is unplugged, so after a restart or reload
  mid-charge the log was never primed and the session was noted as an old one:
  never logged, never announced. The log now primes on the first result, known or
  not, and on `qccdz_v1` also on a plugged status. Depow repeats DP 105 on every
  poll, so it keeps priming on a result only.
- **Optional split between grid, solar and house battery (#89).** The new
  `self_consumption_split` option (off by default) splits each poll's energy using
  the grid sensor and the battery discharge sensor, with the car as the last load in
  the house. Only the grid share is priced at the tariff; solar and battery shares
  use `self_consumption_price` (0, or your feed-in tariff). The cost sensors then add
  `grid_kwh`, `solar_kwh`, `battery_kwh` and `self_consumption` (%). It is an
  estimate, which is why it is opt-in.
- **`tuya_ev_charger_session_ended` event (#90).** Each session written to the log
  is fired on the event bus with its record (energy, durations, cost, tariff and
  origin split, `estimated`, vehicle) plus the entry id and title, so an automation
  can send a summary once the car is unplugged. A session only noted on the first
  poll after a restart is not announced.

- **Clearer labels for the two protection limits (#49, #86).** Contributed by
  @tiiiit74. The settings that were called *Maximum inverter output* and *Total
  household load sensor* are now *Maximum measured-load power* and *Total-load power
  sensor*, since they also work as a per-phase cap on a three-phase installation
  without an inverter. French, English and Czech translations, the missing-sensor
  repair message and the README follow. Wording only: the configuration keys, the
  charging logic and the safety limits are unchanged, and no migration is needed.

## 2.27.0

First stable release of the 2.27 line: it rolls up 2.27.0-beta1 to beta8 (their
entries are kept below) and adds one fix. HACS offers it without enabling beta
versions.

**Two defaults change when you upgrade from 2.26.x:**

- Surplus mode now waits **5 minutes** after a surplus stop before the next surplus
  start (`surplus_restart_lock_min`; set it to 0 for the old behaviour).
- The "re-enter the local key" request only appears after the charger's replies have
  been unreadable for 10 minutes, and the connection is rebuilt once before it does.

New in this line:

- **Regulate on the protection limits alone (#48)**, with automatic recovery.
- **`qccdz_v1` profile** for the dé portable firmwares without DP 102 (#46, #54), and
  qccdz sessions in the session log (#68).
- **Surplus mode options (#75, #72, #43):** `surplus_restart_lock_min`,
  `surplus_stay_at_min_current` (stops at the stop threshold), and
  `surplus_charge_in_off_peak`, all as described in the beta entries below.
- **Session cost can follow a price sensor (#69, #70)**; negative prices work.
- **Fewer false alarms and a sturdier connection:** bounded charger I/O, the
  protection-limit current no longer saws up and down, surplus state survives a
  restart, a refused current write is reported.
- **Czech translation (#51)** and **French and English setup guides** for the dé
  charger (#55).

Fixed since beta8:

- **No more beeping on an empty charger (#96).** Reported and fixed by @rschobben
  (#97): with "Regulate on the protection limits alone", the integration sent a start
  command on every evaluation to a charger with no car connected, and the charger
  beeped every few seconds. The start is now only sent once a vehicle is connected.
  Verified on a dé/Depow 11 kW (`depow_v2`).

## 2.27.0-beta8

Pre-release: HACS offers it only with beta versions enabled.

- **Staying at the minimum current now stops at the stop threshold (#72).** Reported
  by @alexkoel1958: with a start threshold of 750 W, `surplus_stay_at_min_current`
  kept the charge going at 6 A whatever the surplus, because it ignored the stop
  threshold. It now only skips the check that the surplus can pay for the minimum
  current: the charge starts at the start threshold, runs at the minimum current in
  between, and stops once the surplus falls to the stop threshold. Set the stop
  threshold to the surplus below which you do not want to import from the grid.
- **English version of the dé charger setup guide (#55).** The illustrated guide
  written by @tiiiit74 (Smart Life pairing, `local_key`, first test in Home
  Assistant, Tuya Cloud alternative) is now also available in English, with links
  between the two versions and from the README.

## 2.27.0-beta7

Pre-release: HACS offers it only with beta versions enabled.

- **A pause after a surplus stop, before the next surplus start (#75).** Reported by
  @gaetanars: surplus mode stopped after 60 s and restarted after 30 s with
  nothing in between, which can switch the charger's contactor about every 90 s on
  a day of passing clouds. The new `surplus_restart_lock_min` option (default 5
  minutes, 0 = none) holds the next start. Only a stop caused by the surplus arms
  it; a pause, a cap or a session limit does not, and the normal start delay is
  served after it.
- **Optionally stay at the minimum current instead of stopping (#75, #72).** The new
  `surplus_stay_at_min_current` option (off by default) keeps a charge going at the
  minimum current when the surplus can no longer pay for it, and lets one start on
  a surplus below that current, importing the difference. The battery floor, the
  session limits and a pause still stop it.
- **Optionally charge in off-peak hours with surplus mode on (#43).** The new
  `surplus_charge_in_off_peak` option (off by default) lets an off-peak window drive
  a grid charge in surplus mode, with or without a battery sensor; outside the
  window the surplus rules again.
- **The connection is rebuilt once before the key is asked for again (#52).** After
  the 10-minute grace period of unreadable replies, the client is rebuilt and read
  once before the "re-enter the local key" request is raised. A reload cleared this
  state with the same key for @tiiiit74, so the stuck part was the session, not the
  key. If the read still fails, the request appears as before.

## 2.27.0-beta6

Pre-release: HACS offers it only with beta versions enabled.

- **A charge is no longer read as asleep when a 7.4 kW wallbox dims its display
  (#57).** Reported by @nikolaycenov: DP 109 says `SLEEP` during a real charge
  while DP 101 stays at 300, so current and power were forced to 0, the status
  read `sleep` and polling slowed to 40 s. `SLEEP` with DP 101 at 300 is now a
  charge in progress. A paused charge with a stale reading still reads 0.
- **A dé qccdz session stopped from the app reads `paused`, not `charged`
  (#67).** The `charge_complete` trigger no longer fires on a manual stop.
  Contributed by @BTexier.
- **qccdz sessions are logged (#68).** The session log, its cost and the anomaly
  checks now work on firmwares without DP 105, from DP 54 and DP 25.
  Contributed by @BTexier.
- **Session cost can follow a price sensor (#69, #70).** The new optional
  `price_sensor_entity_id` (Tempo, Tibber, Nord Pool...) replaces the two fixed
  prices and is averaged by energy over the session. Contributed by @BTexier.
- **Diagnostics read the manifest off the event loop (#66).** Contributed by
  @BTexier.
- **Polling resumes after `release_connection` (#71).** Once the loan expired, or was
  ended early, the client stayed closed and every poll failed until the
  integration was reloaded. It now reconnects by itself. Contributed by
  @gaetanars.
- **A refused current write is now reported (#73).** When the charger refused a ramp
  adjustment, the decision sensor still showed the reason the controller had
  decided (`adjust_current`, `load_limit_reduced`...). It now shows "The charger
  refused the current", with the decided reason kept in the trace. Contributed by @gaetanars.
- **Surplus state survives a restart (#76).** A Home Assistant restart (or an options
  reload) used to forget the running surplus session, the force-charge switch and
  any pause: a pause no longer stopped the charge in progress, force charge fell
  back to off, and the departure deadline asked for the whole target energy
  again. They are now saved and restored. A restored session is dropped if the
  charger reports no vehicle on the first read; a car unplugged and replugged
  during the outage cannot be detected. Contributed by @gaetanars.
- **A dead timestamp is removed from the surplus controller (#74).** No behaviour
  change. Contributed by @gaetanars.
- **French setup guide for the dé charger (#55).** Step by step, from the
  Smart Life pairing and the `local_key` to the first test in Home Assistant,
  with 22 screenshots and a Tuya Cloud alternative. Written by @tiiiit74.

## 2.27.0-beta5

Pre-release: HACS offers it only with beta versions enabled.

- **A single-phase wallbox no longer triggers the "set Installation phases to 3"
  repair (#35, #57).** Some single-phase units (the 7.4 kW) report a voltage on
  L2/L3 with no current. A phase now counts as in use only when it carries
  current.
- **The re-enter-the-key prompt now says to power-cycle the charger (#34, #52).**
  The charger's Wi-Fi module can get stuck and refuse the session with the key
  unchanged; only a restart clears it.
- **"Charging slower than this car usually does" no longer fires on a healthy
  charger that stays plugged in (#59).** Reported by @MarianBe: on some firmwares
  DP 105's duration runs from plug-in to unplug, so an overnight session of ~9.6
  kW read as ~1 kW. Each session now also records the time spent charging (from
  DP 102, which counts charging only) and the average power, the repair and the
  learned rate use it. Sessions recorded before this release keep the old figure
  until they age out of the last five. The off-peak/peak cost split still uses the
  reported duration.

## 2.27.0-beta4

Pre-release: HACS offers it only with beta versions enabled.

- **New `qccdz_v1` profile for the dé portable firmwares without DP 102 (#46,
  #54).** Contributed by @BTexier. dé portable 3.5/3.7 kW units on firmware 1.1.25
  and later use Tuya's standard EV charger layout (category `qccdz`): power,
  current and voltage as scalar DPs 48/49/50 in tenths, session energy on DP 25 in
  hundredths of a kWh, state on DP 38 (`evse_state`, DP 13 pilot state as
  fallback) and the setpoint on DP 4 (1-16 A). The DP map comes from the device's
  Tuya Thing Model and the scales are checked against real dumps. Like DP 102,
  DP 48/49 keep their last reading after unplugging, so they only count while
  charging. A charge is started and stopped through DP 35 (`charge` / `disabled`),
  as the dé app does: DP 18 is echoed but does not stop a running session. The
  profile assistant now suggests it. **Existing installs on these firmwares must
  pick `qccdz_v1` under the integration options.**
- **`qccdz_v1` no longer caps a 32 A charger at 16 A.** That layout has no DP 152
  to report the charger's own limit, so 16 A was assumed and the circuit-rating
  option could only lower it. A non-zero *Maximum charge current* now replaces the
  16 A default on this profile, up to 32 A.
- **Entities whose DP the profile lacks are disabled once**, the same way as the
  unwired phases and NFC: *Restart*, *Ready to charge* and the charging schedule
  (switch and both times) on `qccdz_v1`. The schedule DP (151) is now part of the
  profile, so a firmware without it is never written to.
- **Per-vehicle energy was never attributed** when no active vehicle had been
  stored: the select showed the first vehicle but the tracker kept none. Setup now
  makes the tracker agree with the select.
- **A short clash over the charger's single connection no longer ends in a
  permanent outage (#52).** Three undecryptable polls (30 s at a 10 s interval)
  raised the "re-enter the local key" banner, and Home Assistant stops polling a
  coordinator after that, so the integration stayed down until the key was typed
  in again -- the same key. The banner now needs the replies to stay unreadable
  for 10 minutes as well; until then the poll keeps retrying. The connection
  health report gained `undecryptable_for_s` to tell the two cases apart.
- **Czech translation (#51).** Contributed by @vsajer: every key of the English
  file, with the `{placeholders}` intact.
- **The French config flow was missing.** `fr.json` had no entry for the mode,
  scan, cloud, cloud-device and credentials steps, so a French Home Assistant
  showed a mix of an old form and English fallbacks. They are translated now,
  and a test checks that every locale has exactly the English keys and
  placeholders, so a new string can no longer ship in one language only.

## 2.27.0-beta3

Pre-release: HACS offers it only with beta versions enabled.

- **Regulate on the protection limits alone (#48).** New option for installs
  that keep surplus mode off, e.g. a house that has priority over the car with no
  solar. The caps used to only reduce the current; now the charge climbs back to
  the highest current they allow, and restarts after a `*_no_headroom` stop. Off
  by default, so nothing changes unless you turn it on.
- **Docs: per-phase limit and fail-safe (#49).** The README explains how to use
  *Maximum inverter output* / *Total household load sensor* as a per-phase limit,
  and what happens when the sensor is unavailable.

## 2.27.0-beta2

Pre-release: HACS offers it only with beta versions enabled.

- **The current no longer saws up and down against a protection limit.** The
  surplus ramp raised the setpoint one step at a time while the load-balancing
  or inverter cap, reading a measurement that wobbles around its limit, dropped
  it straight back, over and over (21 A, 19 A, 21 A, 19 A...). After a cap has
  forced the current down, the ramp now holds for 60 s before climbing again,
  and the decision reason says `protection_hold` while it waits. Reductions are
  never delayed, and nothing changes for installs without a cap configured.

## 2.27.0-beta1

Pre-release: HACS offers it only with beta versions enabled.

- **Documented how the charger is identified.** The Tuya device id (gwId) is the
  identity of the entry, the device and every entity; the MAC is only a
  device-registry connection used for DHCP discovery. This is unchanged
  behaviour, now written down in the code and the README, and pinned by tests
  so a future change cannot silently orphan users' entity history.

- **Negative prices now work.** A negative off-peak or peak price (paid to consume
  at certain hours) could not be entered, because the form only accepted 0 to
  100; one stored some other way was shown as 0 and overwritten with 0 the next
  time the options were saved; and a session was reported as "no cost" whenever
  both prices were zero *or below*. The fields now accept -100 to 100, the sign
  is kept end to end, and only two prices of exactly 0 mean "unpriced". A
  negative cost means a gain.

- **A hung charger can no longer freeze the integration.** Every blocking call to
  the charger (status reads, writes, the port and host probes, closing the
  socket) and the UDP scan now has a time limit, and so does the Tuya Cloud
  lookup. A call that exceeds it drops the connection, which is rebuilt on the
  next access, instead of holding the I/O lock that every poll and command
  waits on. A write that times out is confirmed by reading it back rather than
  reported as failed, since it may have been sent.
- **Services exist before a charger is configured.** They are now registered
  when the integration loads rather than when the first entry does, and each one
  says why it cannot run (no entry loaded, several loaded, unknown entry,
  vehicle tracking off) instead of being missing.
- **Error messages are translated.** Failures raised to the UI and to
  automations now carry translation keys (English and French) instead of fixed
  English text.
- **Surplus evaluation stops with its entry.** It runs as a background task of
  the config entry, and a sensor update that was already queued can no longer
  start one after the entry unloads.
- **Narrower error handling.** Setup only converts the failures it can name into
  "not ready"; the deliberate catch-alls (bookkeeping that must never break a
  poll) are marked with the reason, and a lint rule now rejects new unmarked ones.
- **Typing.** The component is type-checked with mypy in strict mode against
  Home Assistant, in CI, and ships a `py.typed` marker.
- **Internals.** `config_flow.py` is split into the setup steps and
  `options_flow.py`, and the option parsing moves out of `solar_surplus.py` into
  `surplus_settings.py`; the reading of sensors, tariff signals and the battery
  gate moves into `surplus_reader.py`, the current ceilings and the power held
  for announced appliances into `surplus_caps.py`, the profile assistant into
  `profile_assistant.py`, and the metrics helpers into `surplus_metrics.py`
  (`solar_surplus.py` goes from 1792 lines to 977). The charger client is split
  the same way: the data-point profiles go to `dp_profile.py` and the decoding of a
  status read to `charger_metrics.py`, where `decode_metrics` is now a pure
  function testable without a client (`tuya_ev_charger.py` goes from 901 lines
  to 435). All are moves with no change in
  behaviour. The helpers that parse stored options and charger readings (three
  copies of the integer reader, three of the boolean reader, three of the
  "cleared picker" rule) are merged into `option_values.py`, with tests that pin
  the behaviour every former copy relied on; the readers that differ on purpose
  were left alone. One
  options-description field was renamed (`min_value`/`max_value` to
  `option_min`/`option_max`) because it shadowed a field of Home Assistant's
  own number description.
- **Tests.** 622 to 1199, with line coverage measured at 99% (it was 79%). New
  suites cover the coordinator's recovery logic (relocation, key refresh, failure
  messages), entry setup and unload, the client's connection handling, the
  surplus controller's sensor and tariff inputs, the config and options flows,
  the services, entity cleanup, diagnostics redaction, and every platform's
  setup (including a pin on the entities' unique ids, which tie them to the
  user's history and automations).
- **No quality-scale claim.** `quality_scale` is removed from `manifest.json`.
  This is a custom integration distributed through HACS, so no tier is awarded
  and one could not be verified. `quality_scale.yaml` stays as an internal,
  self-assessed checklist and says so.

## 2.26.2

- **Follow-up to #41: uses the charger's own measured voltage, and suggests
  Installation phases via Repairs.** Every watts-to-amps conversion (surplus
  target, both protection caps, the deadline power estimate) now uses the
  charger's real L1 voltage when it has one instead of a fixed 230V — more
  accurate against real grid variance, and specifically relevant for
  solar-heavy grids, which commonly run above nominal from PV export. If the
  charger reports more than one phase while **Installation phases** is still
  at its default of 1, a new Repairs notice suggests setting it to 3 — it
  only suggests, never applies the change itself, since a false positive
  (a 3-phase-capable charger wired to only one phase, with a spurious
  reading on the unused phase) would overshoot the protection caps rather
  than just under-use the surplus.

## 2.26.1

- **Surplus targeting and both protection caps assumed a single-phase
  charger.** Reported by @fcal1986 (#41) — a 3-phase charger targeted up to
  3x the correct current on solar surplus, and **`max_house_power_w`**/
  **`max_inverter_power_w`** let through roughly 3x their configured limit
  too (found while fixing the reported symptom — a safety-relevant gap, not
  just a comfort one). Every watts-to-amps conversion divided by 230 V alone,
  with no notion anywhere of how many phases the charger is wired on. New
  **Installation phases** option (1 or 3, next to the current limits),
  defaulting to 1 so nobody sees a change without opting in — existing
  3-phase installs need to set it explicitly, since there is no reliable way
  to auto-detect phase count.

## 2.26.0

- **New: critical peak pricing (B10).** A departure deadline overrode the
  off-peak wait regardless of price — fine normally, but some tariffs (French
  RTE Tempo's red days, notably) make peak-hour electricity many times more
  expensive on specific days. **Critical peak sensor**, a new optional
  boolean option, suppresses the deadline override during peak hours when
  set: the charge keeps waiting for off-peak instead of silently pulling
  from the grid at the worst possible price. `switch.force_charge` remains
  available as an explicit override. The integration has no built-in notion
  of Tempo or any other specific tariff — point the option at a template
  binary sensor built from whichever colour/price signal you have; the
  README shows a worked example for `hekmon/rtetempo`.

## 2.25.1

- **Off-peak windows and the off-peak sensor had no effect with surplus mode
  off.** Reported by @nilsburg (#43). `_gate_tariff` only ever stopped a charge
  outside the window or force-started one for an urgent departure deadline;
  the plain "we are inside the window, no deadline configured" case fell
  through to the mode-disabled gate and nothing happened, even though
  off-peak windows have started charges without any surplus involvement since
  2.7.0. `_gate_tariff` now also starts the charge for that plain case. Added
  regression tests at both the gate level and the controller level so this
  scenario cannot silently regress again.

## 2.25.0

- **New: `switch.force_charge`.** Requested on #22 and #36: `force_charge_for`
  overrides scheduling (off-peak windows, surplus mode) while still respecting
  the installation, inverter and house-power caps, but the only way to reach it
  was a Developer Tools action. On now starts a forced session at the highest
  current the caps allow; off cancels it, the same as calling the service with
  a duration of 0. The service stays for anyone scripting a specific duration
  or current.

## 2.24.0

- **Starting a charge failed with `Command rejected for DP 140: None`, and the
  switch fell straight back to off.** Reported by @JNow01 (#38) and in #39 — the
  reappearance of #3 one layer down. `_async_send_command` took the raw return of
  tinytuya's `set_value`: a `dict` with an `"Error"` key is a real transport
  failure, but a bare `None` just means the charger sent a 28-byte ACK and no DPS
  echo, which is the *normal* reply to a write-only DP (DP 140 in particular) on
  protocol 3.4/3.5. Both were treated as a rejection, and the check ran *before*
  the read-back that already tolerates a charger which never echoes the DP. Now
  only an `"Error"` dict is a failure; a bare ACK falls through to verification,
  and `button.reboot_charger` no longer logs the same line up to three times.
- **Commands and the background poll could collide on the charger's single
  connection.** A write runs on one worker thread while the coordinator's poll
  runs on another, both on the same non-thread-safe tinytuya `Device`. A command
  landing mid-poll corrupted the socket, and tinytuya then returned `None` — the
  same symptom as above. All access to the device is now serialised behind one
  lock, so a command waits for an in-flight read instead of racing it.
- **Read-back no longer waits out the full retry budget** when a charger simply
  never reports the DP it was told to write: two clean reads without it is
  enough to stop waiting. The budget is still there for chargers that echo the
  DP late.
- **Read-back verification of a numeric DP now compares the number, not its
  truthiness.** A write of DP 101 = 200 (operating state) counted a read-back of
  300 as a match, because both are truthy — so a write the charger ignored
  looked confirmed. Bool DPs (on/off) are unchanged.
- **`switch.charging_session` no longer flicks off then on right after you turn
  it on**, on a charger with no DP 140. Those units report only their operating
  state, and after a start command they step `PAUSE → IDLEINS → WORKING` over
  several seconds — during which the raw state is not "charging" yet. The switch
  now holds the commanded state until the charger's own state agrees, a
  no-cable/fault state rules it out, or 90 s pass. A charger that does report
  DP 140 is unaffected (its echo is immediate).
- **A surplus setting change no longer reloads the whole integration.** Raised
  investigating #36 (a manual `charge_session` toggle appearing to revert to off
  right after disabling surplus mode) and tracked as roadmap **A8**: the
  config-entry update listener reloaded *everything* on any option write —
  `switch.surplus_mode`, every surplus `number`/`select` — and a reload drops the
  charger's single local connection for a couple of seconds, long enough to lose
  a `charge_session` write that lands in the gap. When a change touches only the
  surplus runtime knobs (mode, profile, SOC thresholds, start/stop watts, battery
  discharge budget, ramp cooldowns), the controller now re-reads them in place
  and nothing else is disturbed. Every other option still reloads.
- **A one-off undecryptable poll no longer throws up the "re-pair the charger"
  banner.** Reported by @grinder1337 (#34): on protocol 3.4/3.5 a brief
  session-handshake glitch looks exactly like a rotated `local_key` from the
  outside — the port answers, the reply won't decrypt. The coordinator raised
  `ConfigEntryAuthFailed` on the first one. It now waits for several consecutive
  undecryptable polls before doing so; a single one just fails and the next poll
  recovers on its own. The message says as much, instead of steering straight at
  re-pairing.
- **A live session's L1 current/power is no longer zeroed on a charger whose
  DP 109 string we don't recognise**, as long as it reports DP 140 = true. The
  "hold nothing while not charging" reset was keyed strictly on DP 109 ==
  `WORKING`; a firmware that charges under a different state string had its
  readings blanked (#35). The separate mid-session freeze in #35 still needs the
  reporter's dumps.
- **Diagnostics:** the surplus controller now logs (debug) which decision reason
  stopped a session, to help pin down field reports of a charge ending on its
  own (#39).

The DP 140 command path was checked on the reference charger (which does not
report DP 140): a start/stop now round-trips cleanly, and a poll fired against a
command no longer corrupts the socket. Confirmation on the 3 kW and 11 kW models
in #38/#39 is still welcome before those issues close.

## 2.23.1

- **L1 current kept the last reading after a session ended.** Reported by
  @sailorontherocks (#35): the "hold the last power reading while not charging
  is meaningless" reset introduced for `power_l1` only ever covered power, not
  the current sub-field of the same DP, which some firmwares echo just as
  stubbornly. Current is now reset the same way, on the same `charging` gate.
  Does not address the separate freeze reported mid-session, still under
  investigation.
- **The "invalid credentials" message on an undecryptable reply was misleading
  when the real cause was a transient session failure**, not a stale
  `local_key`. Raised by @grinder1337 (#34): a charger that accepts one local
  connection can look exactly like a rotated key when something else is
  briefly holding that connection, or the handshake glitches for a moment.
  The message now says so, instead of steering straight at re-pairing.

## 2.23.0

- **New: an off-peak sensor, as an alternative to off-peak windows.** Requested
  by @nilsburg (#32): some tariffs, such as Spain's, cannot be written as a
  fixed clock range — the schedule depends on weekday vs. weekend vs. public
  holiday. Point **Off-peak sensor** at a `binary_sensor`/`input_boolean` that
  already reports "off-peak now"; once set, it drives the charge/wait decision
  in place of **Off-peak windows**, including the departure-deadline override.
  A missing or unavailable reading fails open (unrestricted) rather than
  falling back to the windows text, so there is always exactly one source
  deciding "why is it (not) charging." Session cost-splitting, which has no
  history to replay for a live sensor the way it does for windows, is instead
  tallied live while a session the integration itself started is charging, and
  falls back to reconstructing from **Off-peak windows** for any session it has
  nothing tracked for. No behaviour change for anyone who leaves the new option
  unset.

## 2.22.0

- **Off-peak windows (and every other free-text option) couldn't be cleared.**
  Reported by @nilsburg (#30): submitting the options form with e.g. "Off-peak
  windows" left blank silently kept the previous value — the same class of bug
  fixed for entity pickers in 2.21.0, but one layer deeper. These fields' schema
  still carried a voluptuous default, so Home Assistant's own validation refilled
  the stale value before the options flow ever saw the field was empty. Fixed the
  same way the entity pickers were, generalised to all four affected fields:
  `off_peak_windows`, `departure_time`, `vehicles`, and the custom DP profile JSON.
- **Solar surplus now chains into the battery floor, then an off-peak window,
  instead of stopping outright.** Raised by @SergioMonC (#31), who asked how to
  combine solar first, then the house battery down to a floor SOC, then grid
  charging restricted to off-peak hours. The first two already worked; the third
  didn't — with surplus mode on, hitting the battery floor stopped charging
  unconditionally, off-peak window or not, a gap the README called "planned but
  not implemented." It's implemented now: once the battery can no longer
  contribute and an off-peak window is configured, charging switches to
  grid-only for that window, still bound by both protection caps, and hands back
  to solar/battery regulation once the battery recovers or the window closes. No
  new setting, and no behaviour change for anyone without an off-peak window
  configured.
- **New: an external charge-allowed sensor.** Also from #31: a way to block
  charging entirely on a condition the integration cannot see itself, such as an
  inverter's on-grid/off-grid status during a power cut. Point **External
  charge-allowed sensor** at a `binary_sensor`/`input_boolean`; it overrides even
  a `force_charge_for` request, and fails *closed* (blocks) on a missing or
  unavailable reading, since that is exactly when the protection matters most.
- Suite: 489 → **509 tests**.

## 2.21.0

- **Continuous mode's ceiling no longer follows a narrower preset list.** Reported
  by @BadgerBadgerAndFox (PR #24): DP 107's preset shortcuts were overwriting
  `max_current_cfg` (DP 152, the charger's real hardware maximum) instead of only
  setting the floor, so a charger reporting presets `[6,8,10,13]` on a genuine 15 A
  hardware max was silently capped at 13 A. Fixed as submitted, plus a follow-up
  for the case the PR's test did not cover: when DP 152 is absent entirely (some
  firmwares never report it), the preset list's own max is now the fallback
  ceiling instead of the global 32 A maximum.
- **The options form was silently discarding every entity-selector pick on
  save**, while numeric fields in the same form persisted correctly. Reported by
  @SergioMonC (#26): the 2.19.0 move to collapsible sections flattened the
  submitted values for storage, but the code that clears an *emptied* picker kept
  checking the pre-flatten, still-nested payload -- whose top-level keys are
  section names, never field names -- so every entity selector looked "absent"
  and was wiped on every submit, regardless of what was picked.
- Suite: 486 → **489 tests**.

## 2.20.0

- **`quality_scale.yaml`, written honestly.** The manifest had claimed `silver`
  for a long time with no file to back the claim. This is that file, every rule
  checked against the code: all 20 bronze and 10 silver rules met, with the five
  genuine gaps marked `todo` (services registered per-entry rather than in
  `async_setup`, full config-flow test coverage, the entity-platform tests below,
  translated service exceptions, and strict typing) and the inapplicable rules
  marked `exempt`. It also maps the road to gold and platinum.
- **`PARALLEL_UPDATES` on every platform** — 0 on the read-only ones, 1 on the
  writing ones, since the charger accepts a single local connection.
- **The eight untested entity platforms now have tests** (~880 lines that had
  none): switch, select, button, time, binary_sensor, entity, repairs and
  discovery. The write paths get the most attention — the write-skip that avoids
  a needless beep, the failure that must raise rather than be swallowed, and the
  schedule write that must preserve the other end of the window.
- Suite: 439 → **485 tests**.

## 2.19.0

- **The charge curve, taper included.** 2.18.0 learned a single rate; this records
  the instantaneous power against energy already delivered, so it captures the
  taper — the last kWh arriving slower than the first. A departure needing a lot of
  energy is planned against the integrated curve rather than a flat rate, and each
  vehicle's curve is exposed as a diagnostic sensor (disabled by default) with the
  full shape in its attributes. The curve integration refuses to extrapolate past
  what it has actually observed, falling back to the flat rate there.
- **Charge-health anomalies (B12).** Several recent sessions charging well below
  the car's established best, or a run of charges each cutting short, now raise a
  repair notice — a degrading cable, connector or contactor shows up in the history
  first. Deliberately conservative: several agreeing sessions are required, and the
  notice clears itself once a healthy session is recorded.
- **Per-vehicle long-term statistics (B13).** Confirmed and pinned by test: the
  per-vehicle energy sensors are proper energy meters, so the recorder already
  keeps their history and they work in the Energy dashboard. (Retroactive import of
  pre-existing sessions was left out: it needs the recorder API, cannot be tested
  under the stub harness, and adds little over the automatic history.)
- Suite: 409 → **439 tests**.

## 2.18.0

- **Departure planning learns what the car actually achieves.** The estimate used
  the *charger's* rating, which says nothing about the vehicle: a car limited to
  3.7 kW on a 7.4 kW charger had its charging time halved and was started hours
  too late to meet its deadline. Session history has held duration, energy and
  vehicle since 2.10.0, so the rate is derived from it — per vehicle, after three
  usable sessions, taking the best observed rate rather than the mean so
  deliberately slow surplus sessions do not distort it.
- Two safety rules: learning may only ever **lower** the assumed power (more time,
  earlier start), never raise it above what the hardware allows; and a history that
  cannot be read falls back to the old estimate rather than breaking regulation.
- Suite: 389 → **409 tests**.

## 2.17.0

- **Predictive pre-emption** (the limitation documented in 2.13.1). A cap is only
  as fast as its sensor, and a hob is +2 kW in under a second — but Home Assistant
  usually knows *before* the meter. Name the switches that announce a large load
  and their wattage is held back from the car immediately, on the state change
  rather than at the next poll. The reservation **expires** after two minutes, once
  the appliance is in the measurement, so the same load is never subtracted twice.
- **Adaptive polling.** The interval now follows what the charger is doing —
  faster while regulating, slower when idle, slower still asleep — instead of
  polling every 30 s into an empty garage and holding the single local connection
  for nothing.
- **New `release_connection` service.** Lends the local socket to the Smart Life
  app (or `tinytuya`) for a few minutes, then resumes by itself. The socket is
  closed rather than idled, since an open one holds the slot anyway; entities keep
  their last values because the charger is lent out, not broken. Previously the
  only way was disabling the integration.
- Suite: 339 → **389 tests**.

## 2.16.1

- **The options form is grouped into seven collapsible sections** instead of 30
  fields in one flat list: charger and polling, charging current, protection
  limits, vehicles, off-peak/departure/prices, solar surplus, house battery. The
  three most installs never touch start collapsed; the protection limits stay
  open, because a limit nobody notices is a limit nobody sets.
  Purely cosmetic: sections nest the submitted values, and those are flattened
  again before storage, so the stored options keep their flat shape and existing
  installations need no migration.
- **`async_migrate_entry` exists.** Nothing needs migrating yet, but without the
  hook Home Assistant refuses to load an entry whose version it does not
  recognise and the user gets a broken integration with no way back. It also
  refuses an entry written by a *newer* release rather than risk misreading it
  after a downgrade.
- Suite: 331 → **339 tests**.

## 2.16.0

- **Repair notices for settings that fail silently.** A protection limit with no
  sensor never engages; a malformed off-peak window is skipped by design; a
  departure time with no energy target is ignored. None of these raise anything
  today — the feature simply does nothing. Six checks now surface in
  *Settings → Repairs*, and clear themselves once fixed.
- **Inverted grid sensor detection.** If the grid reading consistently falls when
  the car draws more, the sign convention is reversed — which makes surplus
  regulation chase its own tail and load balancing compute more headroom than the
  supply has. Requires three consecutive contradicting observations, ignores
  changes too small to attribute and readings the grid barely followed: a false
  accusation about a working setup would be worse than silence.
- Suite: 312 → **331 tests**.

## 2.15.0

- **The decision reason is readable.** `sensor.surplus_last_decision_reason` is
  now an enum sensor with all 42 reasons translated (en/fr): *"Waiting for
  off-peak hours"* instead of `tariff_waiting_for_off_peak`. Because Home
  Assistant validates an enum state against its options list, a new reason
  without a translation now fails loudly — a test enforces it.
- **The reason sensor's attributes explain the decision**: which gate decided,
  which gates declined before it, and the figures weighed (surplus, thresholds,
  protection cap and its source, the current ladder). "Why is it not charging?"
  is answerable from the UI instead of from a reading of the source.
- **New `dry_run_surplus` service** — the constant had been declared since 2.4.0
  and registered nowhere. It reports what regulation *would* do without writing
  to the charger, as a notification and a bus event. Verified side-effect free:
  the timers are copied and the forecast average is left alone, so asking the
  question cannot change the answer to the next real evaluation.
- Three unused DP constants (`DP_DO_RESET`, `DP_EARCH_FREE_CFG`, `DP_HEARTBEAT`)
  are marked as such rather than deleted: unlike the constants removed in 2.4.0
  they do not claim a feature exists, they document a reverse-engineered protocol
  cross-checked in #5, and that is worth keeping.
- Suite: 304 → **312 tests**.

## 2.14.0

- **The surplus decision layer is extracted.** `_async_evaluate_once` had reached
  **300 lines with 27 exit points**, and the 2.5.0 refactor meant to fix that had
  in fact left the file *larger* (1 197 → 1 425 lines): every feature since added
  another branch. Decisions now live in `charge_gates.py` — no Home Assistant
  import — as an ordered list of gates over an immutable snapshot, returning one
  verdict per cycle. The controller resolves inputs and applies that verdict in a
  single place.
  - `_async_evaluate_once`: **300 → 31 lines**; `solar_surplus.py` 1 425 → 1 254.
  - The 25 near-identical exit blocks collapse to 4.
  - The current ladder is narrowed by the protection caps **when the context is
    built**, so the un-narrowed ladder never reaches a gate. The 2.13.1 ordering
    fix is now a property of the data: the `inspect.getsource` guard that asserted
    on the method's source text is gone, replaced by assertions on the gate list.
  - Start/stop delays, ramp cooldowns and battery hysteresis are testable without
    Home Assistant for the first time.
- **First tests for `surplus_profiles.py`** — the only function that rewrites a
  user's stored options had none — and for **`number.py`**, the current-write path
  that beeps the charger and can interrupt a charge.
- **`ruff format` enforced.** It had never run: 35 of 49 files had drifted,
  including stray 8/16/20-space indents in the surplus controller. Verified
  semantically neutral by comparing every reformatted file's AST.
- Suite: 237 → **304 tests**.

## 2.13.3

Two defects found by writing the state machine's first tests, before touching any
of its logic.

- **A protection reduction wrote twice and left the car slower than the cap
  allowed.** After capping the current, the cycle fell through into surplus
  regulation, which wrote a second time — two DP writes, two beeps. Worse, the
  ramp could not recognise the value just written (the charger still reports the
  old setpoint, no longer on the capped ladder), so it restarted from the minimum:
  a 15 A cap left the car charging at **7 A**. The cycle now ends at the cap and
  regulates normally from the next, refreshed reading.
- **`force_charge_for` under a protection cap gave the slowest rate, not the
  fastest.** Requesting 32 A when a cap had narrowed the ladder to 15 A fell back
  to the *minimum* (6 A), answering an explicit "charge as fast as possible" with
  the slowest possible rate. It now clamps to the highest current still offered.
- `tests/test_surplus_state_machine.py`: the state machine's first coverage —
  start/stop delays, ramp cooldowns in both directions, battery hysteresis,
  protection caps and force charge. It had none, which is why both defects above
  survived several releases.

## 2.13.2

- **tinytuya raised to >= 1.20.0, for a security fix that affects every user.**
  1.20.0 makes the AES-GCM message nonce and the **v3.4/v3.5 session-key client
  nonce** use `os.urandom` instead of a time-derived value, eliminating nonce/IV
  reuse under a session key; GCM frames failing their authentication tag are now
  rejected rather than passed on as raw ciphertext. Every charger this
  integration talks to runs 3.3/3.4/3.5.
- Dependabot's PR bumped only `requirements-test.txt`: its pip ecosystem does
  not understand Home Assistant's `manifest.json`, so the **runtime** requirement
  — the only one users install — was left at 1.16.0 and the fix would have
  reached nobody. A test now fails if the two floors drift apart again.
- CI actions moved to `checkout@v7` and `setup-python@v7`, clearing the
  "Node.js 20 is deprecated" warning on every run.
- Test floors raised to the versions actually exercised (pytest 9.1.1,
  voluptuous 0.16, voluptuous-serialize 2.7, ruff 0.15.22). No functional change:
  `>=` already resolved to these.

## 2.13.1

- **Inverter output limit** (#22, reported by @SergioMonC): `max_inverter_power_w`
  with a total-load sensor. Protects a hybrid inverter whose battery hides a
  sudden household draw from the grid meter — load balancing, which reads the
  grid, is blind to it. Reads *total load* instead; the tighter of the two
  protection caps applies. Documented honestly as risk-reducing, not
  trip-proof: a cap is only as fast as its sensor.
- **Bug fix:** `_ev_power_w` read L1 only, so on a three-phase charger the car's
  draw was under-reported up to 3x and *every* current cap (load balancing
  included) over-stated its headroom — the protection could allow the overload
  it exists to prevent. Now uses total power across phases.
- **Bug fix:** `force_charge_for` bypassed both protection limits. The
  force-charge branch returned before the caps were computed, so forcing a
  charge could push the installation past its breaker or its inverter rating.
  The service overrides *surplus regulation*, not the physical limits of the
  installation. Caps are applied first, and force charge runs on the
  already-capped current ladder.

  (2.13.0 shipped the first two items with this bug still present; it was
  withdrawn, so 2.13.1 is the first release of this feature.)

## 2.12.1

- **Brand icon.** The integration now ships a proper 256×256 (and 512×512 hDPI)
  icon in `brand/`, served locally since HA 2026.3. The file that was there was
  the manufacturer's non-square wordmark — invalid as an icon, and never
  displayed. A conformance test now guards size, squareness, transparency and
  trim, since a bad icon fails silently in the UI rather than in CI.
- Corrected the README: brand assets had **not** in fact been submitted to the
  home-assistant/brands repo, which is why no icon ever appeared.

## 2.12.0

- **Installation current limit** (#21, reported by @SergioMonC): `max_charge_current_a`
  and `min_charge_current_a`. A charger's rating is not its circuit's rating — a
  32 A unit on a 25 A breaker has a real ceiling of 20 A under ITC-BT-52.
  Applied inside `allowed_currents()`, the single list both the number entity and
  surplus regulation draw from, so nothing can write above it afterwards.
  Needs no grid sensor, unlike load balancing.

## 2.11.0

- `sensor.connection_health`: share of polls answered, with consecutive
  failures, last success/failure, fault verdict, relocations and key refreshes
  as attributes. Stays available while the charger is unreachable.
- Diagnostics now carry the integration version, the connection record and the
  last discovery scan.
- **Security fix:** a tinytuya scan record spells the charger identity `ip`,
  `gwId` and `key`, which the existing redaction did not cover. Embedding the
  scan without this would have published the device ID and local key in every
  diagnostics download attached to a public issue.
- Custom DP mappings are validated on save — bad JSON, unknown fields, empty
  values, or two fields on one DP — instead of being silently replaced by the
  default profile.

## 2.10.0

- Session history: each completed session logged with duration, energy,
  off-peak/peak split, vehicle and estimated cost. Last 60 kept.
- `sensor.last_session_cost` and `sensor.session_count` (the latter disabled by
  default).
- New `off_peak_price` / `peak_price` options. With neither set, cost is
  *unknown* rather than 0.
- Fixed before shipping: prices routed through the integer path would have
  rounded a 0.16 tariff to 0; and a restart would have logged the charger's
  stored session as if it had just happened.

## 2.9.0

- Five device triggers (started/finished charging, fault, plugged in, unplugged
  while charging), located by unique_id so renaming the entity does not break
  automations.
- **The CI had been failing on every push and had not been looked at.** hassfest
  rejected the `A`/`B`/`C` evcc translation keys; the labels were dropped, since
  the values must stay uppercase for evcc.
- **The repository had no licence at all**, failing HACS validation and leaving
  nobody with the right to reuse the code. Now MIT.

## 2.8.0

- Three automation blueprints: notifications (including unplugged mid-charge),
  scheduled charging, and vehicle selection from a tracker. `blueprints/` had
  been an empty directory since it was created.
- `set_vehicle_energy` service, to correct a total attributed to the wrong car.
- The four existing services documented, with examples.

## 2.7.0

- Configurable off-peak windows (`22:00-06:00, 12:30-14:30`), wrapping past
  midnight; a malformed window is skipped rather than fatal.
- Departure deadline that overrides the tariff, with a 20-minute safety margin
  and a pessimistic power estimate so the error is towards charging early.
- Load balancing documented (it shipped undocumented in 2.6.0).

## 2.6.0

- Dynamic load balancing: caps the charging current to keep the whole house
  under the subscribed power, and stops if even the minimum will not fit.
  Applies whether or not surplus mode is on.

## 2.5.1

- Tests for the vehicle accounting and Tuya Cloud paths.
- The options form rebuilt as a data-driven table instead of one large literal.
- `async_classify_fault` and `async_tcp_reachable` de-duplicated.

## 2.5.0

- Surplus arithmetic extracted into `surplus_decision.py` — plain values in,
  plain values out, no Home Assistant — and tested directly. The 1 200-line
  controller previously had no tests because exercising the maths meant standing
  up half of Home Assistant.

## 2.4.0

- ruff, coverage config, Dependabot.
- `icons.json`, minimum Home Assistant version declared, manifest completed.
- 19 dead `CONF_*` constants removed: they described tuning that was in fact
  hardcoded.

## 2.3.1

- `.gitmodules` restored — `git clone` had been fetching an empty card directory.
- Fault diagnosis throttled: 2.2.0 ran a TCP connect and often a full read on
  every failed poll, forever.
- Re-authentication flow, so a rotated `local_key` shows a "Reconfigure" banner
  instead of failing silently.
- The rediscovery scan moved out of the update cycle.

## 2.3.0

- Device page reorganised; advanced entities disabled by default, with a repair
  flow to tidy existing installs.

## 2.2.1

- Setup failures distinguish "nothing answers", "the charger refused the
  connection" and "the credentials are wrong". They all previously read as
  *Unable to reach charger with this settings*, which blamed the local key for a
  busy port.

## 2.2.0

- evcc export (`sensor.evcc_status`), per-vehicle energy tracking, repair issues.
- Writes skipped when the charger already holds the target value: every DP write
  makes it beep.

## 2.1.2

- Re-discovery no longer probes unrelated Tuya devices on the network.

## 2.1.1 / 2.0.1

- The options form returned HTTP 500 before it opened: the fix in 2.0.1 was
  valid voluptuous but unserialisable, and Home Assistant serialises the schema
  to draw the form.

## 2.0.0

- Self-healing local control: the charger is relocated by device ID after a DHCP
  change, and the `local_key` re-fetched from the Tuya Cloud after a re-pairing.
- 1 A current steps, three-phase support, session energy tracking.
