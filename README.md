# Tuya EV Charger Local (Home Assistant)

Local Home Assistant integration for Tuya EV chargers over LAN, using `tinytuya`.
No cloud is required to read or control the charger.

Integration Home Assistant locale pour borne Tuya en LAN via `tinytuya`.

Repository: https://github.com/lachand/EV_charger
Author: Valentin Lachand Pascal (GitHub: [@lachand](https://github.com/lachand))

Reference charger: `de-portable-ev-charger-3-5kw-v2`. Also reported working on
the dé Mobile Wallbox 11 kW 3-phase and other dé/Tuya models — see
[Compatibility](#compatibility).

---

## Install

**Requirements:** Home Assistant 2024.11.0 or newer, on the same network (ideally the same
subnet) as the charger, and its `device_id` and `local_key` (the setup below gets them for you).
The only library, `tinytuya`, is installed by Home Assistant itself.

1. Add this repository in HACS (`Integrations` → `Custom repositories` →
   category `Integration`).
2. Install **Tuya EV Charger Local**, then **restart Home Assistant**. A restart is needed
   after every update too: the integration code is loaded once at startup.
3. Add the integration from `Settings` → `Devices & Services` → `Add integration`, and follow
   [Setup](#setup).
4. Check that your model is in the [compatibility table](#compatibility). If it is not, the
   setup detects the closest built-in profile; if nothing fits, see
   [A charger that is not listed](#a-charger-that-is-not-listed).

**Updating.** HACS shows new versions on the integration's page; install, then restart. Read
the release notes before a jump of several versions, and the
[upgrade notes](#upgrading-from-2280) if you come from 2.28 or older. HACS only offers
pre-releases (`-beta`) when *Show beta versions* is enabled on the integration; leave it off
unless you want to test a fix before it is released.

**Keeping your history.** Never delete the integration to change the address or the key: use
[Reconfiguring](#reconfiguring). Deleting it discards the entity history and the energy
statistics.

## Setup

The setup flow offers three ways to get your charger's credentials. Pick one.

### 1. Scan the network (easiest, no account)

Listens for Tuya UDP broadcasts and lists the devices it finds, pre-filling the
IP, device ID and protocol version. You then paste the `local_key`.

Requires Home Assistant to be on the **same subnet** as the charger — UDP
broadcasts do not cross VLANs or most Wi-Fi repeaters in NAT mode.

### 2. Fetch credentials from Tuya Cloud (no manual copying)

Enter your Tuya IoT **Access ID** and **Access Secret**, pick your charger from
the list, and both `device_id` and `local_key` are filled in automatically. The
IP is still resolved locally.

To get those credentials:

1. Create a free account on https://iot.tuya.com.
2. Create a Cloud project (development method **Smart Home**, data centre =
   your region, e.g. *Central Europe*). Note the **Access ID** and
   **Access Secret**.
3. In **Devices → Link Tuya App Account**, add your app account by scanning the
   QR code from the Smart Life app (*Me* → scan icon).

If you keep these credentials configured, the integration can also re-download
the `local_key` on its own when it changes — see
[Automatic recovery](#automatic-recovery).

> Tuya IoT trial projects expire (1 month, extendable to ~6). After expiry the
> cloud lookup stops working; local control is unaffected.

### 3. Enter everything manually

Classic path if you already have `host`, `device_id` and `local_key`, for example
from `python -m tinytuya wizard`, which writes them to `devices.json`.

You can also get the `local_key` with the [Tuya Local Key add-on](https://github.com/vineetchoudhary/tuya-local-key):

[![Open your Home Assistant instance and show the app store with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_store.svg)](https://my.home-assistant.io/redirect/supervisor_store/?repository_url=https://github.com/vineetchoudhary/tuya-local-key)

**Illustrated setup guide for the dé portable charger** (Smart Life, Tuya Local Key, local setup and alternative Tuya Cloud method): [English](docs/fr-de-ev-charger/guide-en.md) · [Français](docs/fr-de-ev-charger/guide-fr.md).

`local_key` is a secret, and it **changes if you re-pair or reset the charger**.

---

## Upgrading from 2.29.0

**A charger that does not report DP 140 (the *do charge* switch) no longer gets its start command
re-sent every cycle** (#165). Such a charger shows a charge only once the car draws current, so while
a car was plugged in and idle the start was written again every cycle, and the charger beeped each
time (about every 8 s on a `depow_v2` 7.4 kW). The start now stops after 90 s and the decision reason
reads `vehicle_not_responding`; see [The car does not resume after a pause](#the-car-does-not-resume-after-a-pause).
Chargers that report DP 140 are unchanged. To go back to the old behaviour, untick *Stop re-sending
the start command to a car that does not answer* in *Charger and polling* and save: a value you
have saved is never overridden.

## Upgrading from 2.28.0

2.29.0 added support for new chargers and a few entities, and changed some readings. Nothing
is removed or renamed: entity ids and history are kept (a test checks it for every charger
we have a capture of). What to expect:

**New entities**
- `number.maximum_current_comfort` (*Maximum current (comfort)*), on every charger and enabled:
  a lower ceiling you can change at runtime, under the circuit rating of the options.
  Leave it at its maximum and nothing changes.
- `sensor.energy_total` (kWh, `total_increasing`): created **enabled** on chargers that report a
  lifetime counter (AFYEEV), **disabled** on the others.
- `select.plug_in_action` now works on `qccdz_v1` chargers (DP 36 `auto_start_enabled`).
- Repair notices and diagnostics: a `profile_mismatch` repair when the selected profile decodes
  nothing, with a one-click switch to the profile that fits; the diagnostics download now
  includes the profile assistant's report.

**Readings that change** (automations and dashboards that depended on the old value should be
checked)
- **dé 11 kW three-phase units on `qccdz_v1`** (seen on firmware 2.1.27-EU)**:** `power_total` now shows the charger's real power; it
  used to show a third of it, and L2/L3 stayed unknown.
- **Solar forecast sensors in Wh or kWh** (Solcast "next hour"): now read correctly. kWh used to be
  read a thousand times too low, so the forecast share of the blended surplus (35 %) was close to zero.
  If you compensated by hand, undo that.
- **`depow_v2` without DP 109:** the status is now taken from DP 101 instead of `unknown`, and a
  protection reported there is an alarm with its `code` and `reason`.
- **Kolanky on `feyree_v1`:** the voltage and the total power were wrong (39 V, 0.2 kW for a
  3.8 kW draw) and the current number entities did not load; both are fixed.
- **Car charge curve:** it now learns from every charge, not only those the surplus controller
  started, so the sensor appears after a charge of a few kWh.
- **AFYEEV:** an end of charge decided by the car now reads *charged* and closes the session with
  its cost; only a stop sent by the integration reads *paused*.

**Behaviour of the regulation**
- After every increase of the current, the load-balancing and inverter caps ignore the lagging
  power reading for 90 s (they used to cut the new current straight back, #118). A real overload
  still reduces the current.
- A write the charger acknowledged but did not apply is sent once more before an error is raised.
- `tinytuya` is now required at 1.21.1 or newer.

**Off by default (nothing changes unless you turn them on):** *Believe the energy counter over a
charger that says it is not charging*, *Hold the charging current from the battery*, *Start
charging at the highest available current*. *Stop re-sending the start command to a car that does
not answer* is off too, except on a charger that does not report DP 140 (see *Upgrading from 2.29.0*, above).

If a charger shows `unknown` entities after the update, use the `profile_assistant` action
(Developer tools → Actions) and attach the diagnostics to a [new issue](https://github.com/lachand/EV_charger/issues).

---

## Automatic recovery

Two things routinely break a local Tuya setup. The integration now heals from
both without any manual reconfiguration.

**The IP changes** (new DHCP lease after a power cycle). The charger is located
again by its `device_id`, which is stable across power cycles, from its UDP
broadcast. If the stored `device_id` is itself stale, candidates are probed with
your `local_key` and the one that answers a real status read is adopted.
Recovery happens in memory, so no reload; the new IP is persisted at the next
startup.

**The `local_key` changes** (after re-pairing). When the control port answers but
payloads no longer decrypt, the key is re-downloaded from the Tuya Cloud and
persisted — only if you configured cloud credentials. Without them, Home Assistant asks for the
new key after a few minutes of unreadable replies (a **Reconfigure** banner). That form takes the
key typed in, or the cloud Access ID and Access Secret to read it for you, and saves them for next
time; **Reconfigure** accepts them too, so a charger set up without cloud access can get them
before it needs them. The charger must still be listed in your Tuya IoT project: after removing
it from the app and adding it back, link your app account to the project again.

Home Assistant DHCP discovery is also declared, so a new lease can update the IP
immediately when the charger's MAC is known. The same request wakes the integration: a charger
that is switched off when idle is connected as soon as it powers up, instead of at the next
retry Home Assistant schedules (which grows up to 10 minutes on recent versions), with no automation needed.

A charger that is off when Home Assistant starts (or when the integration is set up) no longer
holds the entry back: the entry loads with its entities unavailable, and the integration asks the
charger again on its own, every 30 s at first, then every minute and every two minutes if it stays
silent (the `connection_health` sensor keeps saying why). Home Assistant's own retry, which waits up
to 10 minutes, is not involved any more. The setup waits at most 5 seconds for the charger's first
answer, so a charger that is off does not hold up Home Assistant's startup either. A charger whose
key was rejected is still reported at once, with the request for the new key.

When the charger is on another network from Home Assistant (a VLAN), its DHCP request never
arrives. Call [`reconnect`](#reconnect) from an automation instead, for example when a power
sensor on the charger's line starts to read something.

> Still, the most robust fix is a **DHCP reservation** on your router. Automatic
> recovery is a safety net, not a substitute.

---

## Readings that stay frozen

Some chargers answer, and answer **old numbers**. The Wi-Fi module serves cached values for its
power, current and voltage and refreshes them only about every **10 minutes** (a Tuya platform
log quota, confirmed by the vendor), while the charger's own screen is live. It was seen on the
dé 7.4 kW wallbox (#35), on a `depow_v2` at rest (#118) and, in a different form, on a 3 kW unit
cut off from the internet (#144). The charger is reachable, the entities are available, and
nothing looks wrong, except that the numbers do not move.

> [!IMPORTANT]
> **What it does to the regulation.** The integration subtracts the car's power from the meter
> to find the surplus. With a frozen reading the car looks like it draws what it drew ten
> minutes ago, so the current **climbs, then stops at a plateau**: the car draws more than the
> charger says, the surplus looks smaller than it is, and the regulation holds back. The load
> balancing and inverter caps are fed the same stale figure.

**Is it yours?** Open `sensor.connection_health`:

- `readings_unchanged_for_s` is how long the voltage, temperature and session counters have not
  moved. A long value while the charger is idle is normal; a long value **during a charge** is
  the cache.
- `readings_stale` is `true` when a charge is running and nothing has moved for 3 minutes.

> [!NOTE]
> We tried to force a refresh from the integration, on real chargers. The `UPDATEDPS` command
> changed nothing (7.4 kW wallbox, #35), and a permanent local connection with a listener
> received no push from the module (PR #104, closed). A write to the DP 188 *refresh* data point
> is still unconfirmed (#118). The module serves what it serves, and the vendor says it is a
> platform limit. That is why the two options below take the figure from somewhere else.

### Option 1: a power sensor on the charger's line (the reliable one)

Set **Charger power sensor** (`ev_power_sensor_entity_id`, under *Charger and polling*) to a
meter that measures **only the charger's line**: a Shelly Pro EM, an ESP32 with a CT clamp, a
smart plug that reports power. It is read live by the regulation and by the protection caps,
in place of the charger's own figure.

> [!WARNING]
> - Pick the sensor **on the charger's line**, not the grid meter and not the whole house: a
>   house total would be read as the car's draw.
> - W and kW are both understood. A negative reading counts as 0.
> - If the sensor is unavailable, the integration does **not** read it as zero and does not stop
>   the charge: it falls back to the estimate below, if you enabled it, then to the charger's own
>   figure.
> - The charger's own power entities, the session cost split and the vehicle charge curves keep
>   using the charger's figure; the line sensor feeds the surplus regulation, the load-balancing
>   and inverter caps and the integration's running session energy.

### Option 2: estimate from the setpoint (off by default)

Set **Use the setpoint's power when the charger's readings stay frozen**
(`stale_readings_use_setpoint_s`) to a number of seconds, **180 is a good start** (60 to 3600;
0 turns it off). While the car charges and none of the charger's readings has moved for that
long, the regulation takes **setpoint x line voltage** (x 3 on a three-phase installation) as the
car's draw. It is back to the charger's figure as soon as a reading moves.

> [!WARNING]
> **It is an upper bound, not a measurement.** A car draws at most what it is offered, and often
> less (a nearly full battery, a hot day). With the estimate the surplus can look **larger than it
> is**, and the car then keeps a current that the sun does not fully cover, so a part is drawn from
> the grid. The load-balancing and inverter caps **do not use the estimate** (an over-stated car draw
> would under-state the house and loosen a safety limit): they keep reading the line sensor if you set
> one, or the charger's figure as before. If you can add a meter, prefer option 1.
>
> It only acts during a charge, and only when the readings have really stopped moving. A charger
> that never reports a voltage, a current or a session counter during a charge (some AFYEEV
> layouts) looks frozen to it all the time: for those, use option 1, or
> *Estimate the power from the current setpoint* (#139).

When both are set, the line sensor wins.

### A charger that goes silent when its internet is blocked (#144)

One 3 kW unit stops updating after about two days when its internet access is blocked, and
works again as soon as it is allowed. The module appears to need the Tuya cloud to keep its
local answers fresh. If you block the charger from the internet, **let it reach the Tuya cloud**
(it is only used by the module itself, the integration never talks to it), or give it back its
access when `readings_unchanged_for_s` climbs.

---

## Charging current

Chargers advertise a short list of currents in DP 107, e.g. `[6, 8, 10, 13, 16]`.
That is only the set of shortcuts the Tuya app displays — **not** a hardware
limit. Verified by writing 11 A to a charger that advertises the list above and
reading it back successfully.

So `number.charge_current` accepts **any value in 1 A steps**, from the charger's
minimum up to its own maximum (DP 152, or the maximum the profile reads: DP 113 on
`feyree_v1`). Turn off the `continuous_current` option if your charger really is
restricted to the advertised steps.

Three limits narrow that range, and only ever narrow it: the charger's own maximum, the
**circuit rating** (`max_charge_current_a`, set in the options and meant for the breaker),
and `number.maximum_current_comfort`, a lower ceiling you can change from a dashboard or an
automation (a slower overnight charge, room for another heavy load). The comfort ceiling
never exceeds the circuit rating, is kept across restarts, bounds the surplus and protection
regulation and `force_charge_for`, and lowers a running charge when you lower it. A maximum
reported as 0 or unreadable is treated as unknown, not as "no current".

---

## Surplus mode

Charge the car from solar surplus only.

### Setting it up

Surplus mode needs one thing: a sensor reporting your **grid** power, not your
solar production.

1. Open the integration's **Configure** dialog.
2. Set **Grid power sensor** to any `sensor.*` entity whose state is a number in
   watts. Every sensor entity is selectable, so if yours does not show up, check
   that its state is numeric and that it is not `unavailable`.
3. Sign convention: **positive when importing** from the grid, **negative when
   exporting**. If yours is the other way round, tick **Invert grid sensor sign**
   rather than creating a template sensor.
4. Set **start** and **stop** thresholds (W). Charging starts once the available
   surplus stays above the start threshold, and stops below the stop threshold.
   The stop threshold is clamped to never exceed the start threshold.
5. Turn on `switch.surplus_mode`.

To check it is working, watch `sensor.surplus_raw_w` (what the integration reads
from your sensor, after any inversion) and `sensor.surplus_last_decision_reason`,
which says in plain, translated language why it started, stopped, or did nothing
— *"Waiting for off-peak hours"*, *"Reduced to stay under the inverter output
limit"*, *"About to start — waiting to confirm the surplus holds"*.

That sensor's **attributes** carry the reasoning: which decision gate decided,
which ones declined before it, and the figures they weighed. If you want the same
answer on demand without waiting for a poll, call
[`dry_run_surplus`](#dry_run_surplus).

Everything else — battery thresholds, forecast, curtailment — is optional.

### Behaviour

- `classic` vs `zero_injection` is auto-detected: a curtailed-power sensor
  selects `zero_injection`, otherwise `classic`.
- Battery hysteresis: above the high threshold the battery may contribute,
  below the low threshold it may not.
- Optional battery net-discharge guard: discharge above the configured budget is
  subtracted from the available surplus, downshifting rather than stopping when
  possible. The sensor reads **positive while the battery discharges**; if yours
  goes negative when discharging, tick the invert option. Negative (charging)
  values count as 0.
- Forecast is optional and used only as an anti-drop guard, to avoid stopping on
  a short cloud transient. Use a **power** sensor (W or kW) for the upcoming
  production, such as a "next hour" estimate, not an energy (kWh) sensor.
- Quick profiles via `select.surplus_profile`:
  - `eco` — conservative, avoids battery discharge
  - `balanced` — default
  - `fast` — reacts sooner, starts on less surplus
- The rest (ramp, delays, cooldowns, protections) is fixed internally. Line
  voltage is fixed at 230 V; scale it for your installation with
  **Installation phases** below.

### Installation limit

A charger's rating is not its circuit's rating: a 32 A unit is often wired to a
smaller breaker, and many wiring rules require the circuit to be sized above the
charging current (Spain's ITC-BT-52 asks for 125 %, making 20 A the real ceiling
on a 25 A breaker).

Set **Maximum charging current** to what your *installation* can carry (`0` uses
the charger's own limit). It caps `number.charge_current` **and** everything
surplus regulation and load balancing may write — they all draw from the same
list, so nothing can widen it afterwards.

**Minimum charging current** raises the floor, for cars that refuse to start
below 8 A.

For a lower limit *for now* (a slower overnight charge, room for other heavy loads),
use the **Maximum current (comfort)** number entity (`number.<charger>_max_comfort_current`,
in the device's configuration section). It ranges from the charger's lowest current up
to the circuit rating above, never over it, so it is safe to put on a dashboard or drive
from an automation. Everything that writes a current stays under it: `number.charge_current`,
surplus regulation, *Regulating on the protection limits alone* and `force_charge_for`;
lowering it during a charge brings the running current down to it. It is kept across
restarts, and putting it back at the top of its range removes the extra limit. Changing it
does not reload the integration.

Unlike load balancing below, this needs no grid sensor: it is a fixed property
of your wiring, not a live measurement.

**Installation phases** (1 or 3) is the other fixed wiring property, and the
one that matters most if you skip it: a charger applies the same current
setpoint to every phase it is wired on, so the power it actually draws is
`phases × line voltage × current`, not just `line voltage × current` (line
voltage is the charger's own measured reading when available, 230 V
otherwise). Every watts-to-amps conversion — the surplus target, **and** both
protection caps below — assumes single-phase until you set this to 3. On a
3-phase charger left at the default, surplus mode targets roughly 3× the
correct current, which imports from the grid instead of using only the
surplus (#41), and both protection caps let through roughly 3× their
configured limit.

There is no *reliable* way to detect this automatically — a charger model
capable of three phases but wired to only one can report a spurious reading
on the unwired phases, and treating that as "three phases" would be the
dangerous direction (overshooting the caps), unlike the reverse mistake —
so a 3-phase installation must set this explicitly. If the charger reports
readings on more than one phase while this is still at its default, a
Repairs notice suggests setting it to 3; it never changes it for you.

---

## Load balancing

Set **Maximum house power** to your subscribed power in watts (`0` disables it).
Using the same grid sensor as surplus mode, the integration keeps the whole
house — car included — under that limit: it caps the charging current, and stops
charging outright if even the minimum current would not fit.

This is a safety limit, not a surplus feature: it applies **whether or not
surplus mode is on**, and by default nothing raises the current above the cap
afterwards (see [Regulating on the limits alone](#regulating-on-the-limits-alone)
to change that).
With no grid sensor, or when its reading is unavailable, no cap is applied —
capping on a stale measurement would be worse than not capping at all.

Typical case: a 6 kVA subscription with the oven, the hob and the car all on.

---

## Inverter output limit

For hybrid inverters with the house wired to the inverter's backup (Load)
output, so that everything the house consumes passes through the inverter.

Set **Maximum measured-load power** to a little under the inverter's rating (e.g.
`5500` for a 6 kW inverter) and point **Total-load power sensor** at a sensor
reporting the *whole* house consumption. The car is capped so that total load
stays under the inverter rating, stopping the session if even the minimum
current will not fit.

**The difference from load balancing is the measurement point, and it is the
whole point.** Load balancing reads the grid meter. That does not work here: when
the house suddenly draws more — a hob, an oven — a hybrid inverter covers it from
the battery, so the **grid meter stays near zero while the inverter is being
overloaded**. Only a total-load reading sees it. So this limit reads total load,
not the grid.

Two things worth being clear about:

- **It reduces the risk, it cannot guarantee no trip.** A hob is a ~2 kW step in
  under a second. The integration reacts as soon as your load sensor updates —
  which is fast for a local Modbus sensor, slow for a cloud one — but a cap can
  only ever be as quick as its input. Leave a margin (the `5500`-for-`6000`
  above), and keep **Maximum charging current** set as a static backstop.
- Like load balancing, it does nothing without a working sensor: a cap from a
  missing or stale total-load reading is worse than none.

Both protection limits can be set at once; the tighter of the two applies — and
they also bound `force_charge_for`, since forcing a charge overrides scheduling,
not the physical limits of the installation.

### Per-phase limit on a three-phase installation

The two limits work without any inverter or solar panels, which is the point
when the house must keep priority over the car. The names are the misleading
part: on a single-phase charger fed from a three-phase installation, read them as
"the limit of the phase the charger is on".

| Setting | What to put in it |
|---|---|
| **Total-load power sensor** | Power of the **charger's phase**, charger included (one sensor per phase is the usual setup; pick the right one) |
| **Maximum measured-load power** | The power you accept on that phase, in watts (e.g. `3680` for 16 A at 230 V) |
| **Installation phases** | How the **charger** is wired (`1` for a single-phase charger), not the installation |

The cap is independent of surplus mode and of the **Grid power sensor**: you can
use it with surplus mode off and no grid sensor at all.

### If the sensor goes away (fail-safe)

- **Sensor `unavailable` or missing**: no cap is applied and the **last setpoint
  is kept**. The integration does not guess; a cap from a stale reading would
  either stop a healthy charge or fail to protect.
- **Stopping the charge when the measurement is lost**: use **External
  charge-allowed sensor**, which fails *closed* (an `unavailable` sensor blocks
  charging). Point it at a template `binary_sensor` that checks both that the
  measurement exists and that it is fresh:

  ```yaml
  template:
    - binary_sensor:
        - name: "Charger phase measurement is fresh"
          state: >
            {% set s = states.sensor.house_power_phase_l1 %}
            {{ s is not none
               and s.state not in ['unavailable', 'unknown']
               and (now() - s.last_updated).total_seconds() < 120 }}
  ```

- **Restarting after such a stop** is not automatic unless you also enable
  [Regulating on the limits alone](#regulating-on-the-limits-alone): the
  external sensor blocks the charge, and once it allows it again the charge starts
  again only with that option, a surplus start or a manual start.

### Regulating on the limits alone

By default a cap only ever **reduces** the current. With surplus mode off, that
leaves the charge stuck at the reduced value (or stopped) when the headroom comes
back. Turn on **Regulate on the protection limits alone** and, with surplus mode
off, the integration instead aims for the **highest current the caps allow**:

- it steps the current up (ramp step and up-cooldown as usual, plus the 60 s hold
  after a cap reduced it) until it reaches the cap, which follows your headroom;
- it reduces in one write when the cap drops, and stops when not even the minimum
  current fits (`*_no_headroom`);
- it starts the charge again, at the minimum current, as soon as headroom returns.

Typical case: a house that has priority, no solar, a 16 A single-phase charger on
a three-phase supply and a sensor per phase. 16 A normally; less when the heat
pump starts; stopped if nothing is left; back up automatically afterwards.

It needs at least one limit with a working sensor: without a reading nothing is
regulated and the last setpoint is kept. A pause, a tariff window and the external
sensor keep priority over it, and with surplus mode on it has no effect.

Enable **Start charging at the highest current allowed by the protection limits**
under **Protection limits** to start directly at the available ceiling instead
of ramping up from the minimum. This optional setting is off by default and only
applies with **Regulate on the protection limits alone** enabled and surplus
mode off. For example, a 16 A charger starts at 16 A when there is room, or 9 A
when the house leaves that much headroom. This also handles a charger that starts
itself before Home Assistant observes the connection.

While unplugged, it parks the setpoint at the installation minimum (normally
6 A) once, then leaves it alone as household load changes. That reset can produce
one beep. It sends no start command without a vehicle. While charging, reductions
still take effect immediately and subsequent increases retain the existing ramp
and protection hold. A restart during the protection hold starts at the minimum.
Without a usable protection reading, it keeps the existing connected setpoint.

### Reacting before the meter moves

The caveat above — a cap is only as fast as its sensor — has an answer for the
loads Home Assistant knows about in advance. Set **Entities announcing a large
load** to the switches that turn on *before* the draw appears:

```
switch.hob: 3000, switch.oven: 2500
```

When one of those turns on, its wattage is held back from the car **immediately**,
without waiting for the power sensor. The integration also subscribes to those
entities, so it reacts on the state change rather than at the next poll.

A reservation is a bridge over the sensor's latency, not a standing allowance: it
expires after two minutes, by which time the appliance is in the measurement.
Without that expiry the same 3 kW would be subtracted twice and the car would stay
throttled for as long as the hob was on.

### Adaptive polling

The charger accepts one local connection, so the poll interval follows what is
happening rather than staying fixed: faster while a charge is being regulated,
slower when a cable is merely plugged in, slower still when the charger is asleep.
Your configured interval sets the scale; only its shape is adjusted.

---

## Off-peak hours and departure time

Two optional settings, both empty by default and both inert until filled in:

| Option | Example | Meaning |
|---|---|---|
| **Off-peak windows** | `22:00-06:00, 12:30-14:30` | Only charge during these hours |
| **Departure time** | `07:00` | Be ready by then… |
| **Energy needed by departure** | `20` | …with this many kWh delivered |

With windows configured, charging waits for off-peak. The deadline overrides
that: once waiting any longer would miss the departure — the remaining energy at
the current charging power, plus a 20-minute safety margin — the charge starts
immediately, off-peak or not. A departure time without an energy target does
nothing, since there is no way to know how long the charge takes.

Malformed windows are ignored rather than fatal, so a typo narrows the schedule
instead of breaking the integration.

### Off-peak sensor, as an alternative to windows

Some tariffs cannot be written as a fixed clock range — a schedule that depends
on weekday vs. weekend vs. public holiday, for instance. For those, point
**Off-peak sensor** at a `binary_sensor.*` or `input_boolean.*` entity that
already reports "off-peak now" (tick **Invert** if `on` means peak instead).

Once set, the sensor is authoritative: **Off-peak windows** stops driving the
charge/wait decision, even if both are configured. Windows remain useful as a
fallback for session cost-splitting (below) and can stay filled in.

A missing or unavailable reading fails **open** — charging is treated as
unrestricted, the same as leaving the feature unconfigured — rather than
falling back to the windows text. That fallback is deliberate: once you have
pointed this at a sensor, that sensor is the one thing this feature consults,
so "why is it (not) charging" always has one answer instead of depending on
which of two sources happened to be reachable.

Session costing (see **Session history and cost**, below) reads this sensor on
every poll, so each kWh lands in the off-peak or peak share that was in force
when it was drawn.

The time needed is estimated from your car's own **charge curve**, learned from
past sessions, not from the charger's rating. A vehicle limited to 3.7 kW on a 7.4 kW charger would
otherwise have its charging time halved and be started hours too late to meet the
deadline. Learning kicks in after three usable sessions, is tracked per vehicle,
and may only ever *lengthen* the plan — a stray record can never shorten it and
put the departure at risk. While a charge is running the live measurement is used
instead, since nothing beats it.

Because the instantaneous power is recorded against how much has already been
delivered, the curve captures the **taper** — the way the last kWh come in slower
than the first as the battery fills. A departure that needs a lot of energy is
then planned honestly, allowing for that slow tail rather than assuming a flat
rate to the end. Each vehicle's curve is exposed as a diagnostic sensor
(`sensor.<car>_charge_curve`, disabled by default) with the full shape in its
attributes, so it can be plotted.

**With surplus mode on**, regulation chains three tiers: solar first; then, if
a battery SOC sensor and thresholds are configured (see **Surplus mode** →
battery, above), the house battery down to its low threshold; then, if an
off-peak window is configured here, a grid-only charge restricted to that
window instead of stopping outright once the battery floor is hit. It starts
the moment the window opens (or immediately, if the floor is already hit while
inside it), still capped by both protection limits above, and hands back to
solar/battery regulation once the battery recovers or the window closes. No
extra setting: it reuses **Off-peak windows** / **Departure time** / **Energy
needed by departure** as-is. Without an off-peak window configured, hitting
the floor still stops the charge outright, exactly as before.

### Critical peak pricing (e.g. a red Tempo day)

**Departure time** exists to override the off-peak wait when waiting any
longer would miss it — but that override pulls from the grid regardless of
price. Some tariffs have days where the peak-hour price is not just higher
but prohibitive: French **RTE Tempo**'s red days are the common case, priced
many times a normal peak hour.

Point **Critical peak sensor** at a `binary_sensor.*` or `input_boolean.*`
entity that reports "today's peak hours are exceptionally expensive" (tick
**Invert** if `on` means normal pricing instead). When it is on during peak
hours, the departure deadline no longer overrides the wait — the charge
keeps waiting for off-peak, same as with no deadline configured at all.
`switch.force_charge` (or the `force_charge_for` service) remains available
as an explicit override if the car genuinely has to charge right then.

This integration has no built-in notion of Tempo, or of any other specific
tariff — it only understands one boolean. For Tempo, build it with a
[template binary sensor](https://www.home-assistant.io/integrations/template/)
over whichever Tempo integration you use, for instance
[`hekmon/rtetempo`](https://github.com/hekmon/rtetempo):

```yaml
template:
  - binary_sensor:
      - name: "Tempo critical peak"
        state: "{{ is_state('sensor.rte_tempo_couleur_actuelle', 'Rouge') }}"
```

The same mechanism works identically for a day-ahead spot-price threshold or
any other signal your utility exposes — template whatever "today is
exceptionally expensive" means for you into one boolean.

---

## Blocking charging on an external condition

For an inverter that can go off-grid, or any other boolean condition that
should stop charging outright, point **External charge-allowed sensor** at a
`binary_sensor.*` or `input_boolean.*` entity. `on` (or the opposite, with
**Invert** ticked) means charging may proceed; anything else — `off`,
unavailable, missing — stops it immediately, overriding even an explicit
`force_charge_for` call, since the point is protecting the house battery from
an EV load it cannot support during an outage. This applies whether or not
surplus mode is on.

Optional and inert until an entity is set. Unlike the power sensors elsewhere
in this integration, a missing or unavailable reading here fails **closed**
(blocks charging) rather than open, since a gap in the reading is exactly when
this protection matters most.

---

## Per-vehicle energy tracking

Set the `vehicles` option to a comma-separated list, e.g. `Zoe, Kangoo`. That
adds a `select.active_vehicle` entity plus one cumulative energy sensor per car.
Charged energy is attributed to whichever car is selected, and totals survive
restarts.

The charger cannot know which car is plugged in, so the select is manual — but
it is a normal entity, so an automation can flip it from a BLE/GPS tracker, an
NFC tag, or anything else that identifies the car.

---

## Energy Dashboard

Add `sensor.energy_session` as a device consumption source.

Most of these chargers expose **no lifetime meter** — only a per-session counter that
resets. The sensor is therefore published as `total_increasing`, which is exactly
the contract for a resetting meter: Home Assistant treats each reset as a new
cycle and accumulates a correct running total.

A charger that does report a lifetime counter (the AFYEEV, `afyeev_v1`) also gets
`sensor.energy_total`, which never resets and is the better source for the dashboard:
the session counter of that charger only moves when a session ends, so a reset that
Home Assistant misses costs a session, while the lifetime counter cannot. On the other
chargers that sensor is created disabled.

---

## Exposed entities

**Sensors** — `status` (see below), `voltage_l1`, `current_l1`, `power_l1`, and on
3-phase models the matching `*_l2` / `*_l3`; `power_total`; `energy_session`, `energy_total` (chargers with a lifetime counter),
`session_duration`; `last_session_energy`, `last_session_duration`;
`temperature`, `work_state`, `work_state_debug`, `downcounter`, `selftest`,
`alarm`, `adjust_current_options`, `product_variant`; surplus diagnostics
(`surplus_raw_w`, `surplus_effective_w`, `surplus_target_current_a`,
`surplus_battery_discharge_over_limit_w`, `surplus_last_decision_reason`).

**Number** — `charge_current`, `max_comfort_current`, surplus thresholds, battery thresholds.
**Switch** — `charge_session`, `nfc_enabled`, `surplus_mode`, `schedule_enabled`.
**Select** — `surplus_profile`, `plug_in_action`, `active_vehicle` (when
`vehicles` is set).
**Time** — `schedule_start`, `schedule_end`.
**Binary sensor** — `surplus_regulation_active`.
**Button** — `reboot_charger`, `ready_to_charge`.

`sensor.alarm` names the bits set and, on a `depow_v2`, the `code` and `reason` of a protection
(400 `overcurrent_protection`, 504 `control_pilot_fault`, ...), and keeps `last_alarm`,
`last_code`, `last_reason` and `last_alarm_seen_at` across restarts: the charger stops
reporting an alarm once it clears, so a night-time protection is still readable in the morning.

`sensor.status` is an enum with stable, translated values — `sleep`, `idle`,
`plugged_in`, `charging`, `waiting`, `fault`, `paused`, `charged` — decoded from
the charger's raw state string. Prefer it over `work_state_debug` in
automations: the raw strings are firmware-specific, these values are not.

`select.plug_in_action` controls what the charger does when a cable is plugged
in: **Prompt**, **Start charging**, or **Do nothing**. Setting it to *Do nothing*
is the supported way to stop a car auto-starting a charge. It is unavailable on
firmwares that do not report it.

`button.ready_to_charge` returns the charger to its ready state after a session.
On some firmwares that is what clears a stale power reading.

`sensor.evcc_status` reports the IEC 61851 letter [evcc](https://evcc.io)
expects — `A` (no vehicle), `B` (connected), `C` (charging) — so the charger can
be driven as an evcc custom charger. `WORKING` can linger after a completed
charge, so `C` additionally requires power to actually be flowing.

Writes are skipped when the charger already holds the target value: every DP
write makes the charger beep, and controllers re-assert the same setpoint on a
timer.

## Connection health

`sensor.connection_health` reports the share of polls the charger answered, with
the details as attributes: consecutive failures, last success and last failure,
the cached fault verdict, how many times the charger was relocated after an IP
change, how many times the `local_key` was re-fetched, and `readings_unchanged_for_s`:
how long the voltage, temperature and session counters have not moved. A long value
while the charger is not charging means its module is serving cached values (#35, #118);
it is a limit of the module, not of the integration. `readings_stale` is `true` when a charge is
running and the readings have not moved for 3 minutes: see
[Readings that stay frozen](#readings-that-stay-frozen) for what it does to the regulation and the
two options that work around it.

It stays **available while the charger is unreachable** — that is when it is
worth reading. A Tuya charger accepts a single local connection, so contention
with the Smart Life app shows up as intermittent failures rather than a clean
outage, which is invisible on every other entity.

The same information, plus the last discovery scan, is included in the
diagnostics download.

---

## How the charger is identified

Home Assistant knows your charger by its Tuya **`device_id`** (also called the
gwId). It is set at the factory and survives power cycles, re-pairing and a new IP
address. The first time an entry is set up, the integration saves an **identity**
(the `device_id` the charger has then) and builds the device and every entity's
`unique_id` from it. That is why changing the address, the `local_key`, or even the
charger itself (see [Replacing a charger](#replacing-a-charger-warranty-swap)) never loses
your history.

The **MAC address** is not an identity. It is learned from the network scan and
registered only as a *connection* of the device, so DHCP discovery can follow the
charger when its IP changes. If you ever replace the charger's Wi-Fi module, the
MAC changes and nothing else does.

Rewritten for you when they change: the IP address, the learned MAC and, if you
configured cloud credentials, the `local_key`. Do not edit the `device_id` by
hand: it would create a second set of entities instead of continuing the old one.

---

## Reconfiguring

Use **Configure → Reconfigure** to change the address, `device_id` or
`local_key` without deleting the integration — deleting it would discard the
entity history and energy statistics.

### Replacing a charger (warranty swap)

Reconfigure is also how you move to a replacement charger and keep everything: the entity
ids, their history and energy statistics, the sessions log, your automations, scripts and
dashboards. Pair the new unit with the Smart Life app, then **Configure → Reconfigure** and
enter its `device_id`, `local_key` and IP address. The entities stay keyed on the first
charger's identity, so nothing is renamed or duplicated. The stored MAC is forgotten (the new
unit has another one) and learned again from the next discovery.

A `device_id` already used by another charger of this integration is refused. Entries created
before this was added keep the `device_id` they have today as their identity, so nothing
changes for them.

## Development

```bash
tools/ci.sh          # replays the CI locally: ruff, mypy, unit tests, real-Home-Assistant tests
tools/ci.sh --fast   # without the real-Home-Assistant tests
```

`tools/ci.sh` builds Python 3.13 environments under `.venv-ci/` with [uv](https://docs.astral.sh/uv/)
(the interpreter decides which Home Assistant mypy checks against), so run it before every push.

Two suites:

- `tests/` stubs Home Assistant, so it runs anywhere in seconds. It asserts DP decoding against
  payloads captured from real hardware, and guards the regressions that have reached users
  (options-form serialisation, secret redaction in diagnostics, every module importing, the range
  of offered currents on a grid of odd values).
- `tests_ha/` runs the integration on a real Home Assistant, with only the network edge faked.
  `tests_ha/devices/` holds the DPs of every charger people reported (one JSON each, the issue is
  named in it); a test loads each, checks nothing logs an error, that the current numbers are
  valid and that **no entity an earlier version created has disappeared**
  (`tests_ha/snapshots/entities.json`). To add a charger, drop its `raw_dps` in a new file and run
  `UPDATE_SNAPSHOTS=1 pytest -c tests_ha/pytest.ini tests_ha`.

The compatibility tables are rendered from `docs/compatible-chargers.json` with
`python tools/compat_table.py`. `docs/depow-dp-map.md` records what each depow data point is and
how sure we are.

On single-phase chargers the L2/L3 sensors stay **unavailable** rather than
reporting a misleading 0 V. Power reads 0 whenever the charger is not actively
charging, instead of holding the last value.

---

## Opt-in options at a glance

Everything below is **off or empty until you set it**: installing or updating changes none of
these behaviours by itself. The one exception is flagged in the first row. Each row links to the
section that explains it; read the last column before you switch one on.

### Switches

| Option (`key`) | What it changes | Before you turn it on |
|---|---|---|
| *Stop re-sending the start command to a car that does not answer* (`stop_resending_unanswered_start`) | After 90 s without a charge, the start is no longer re-sent; the decision reason reads `vehicle_not_responding` | **On by default, on a charger that does not report DP 140** (#165), off elsewhere; a value you saved always wins. See [The car does not resume after a pause](#the-car-does-not-resume-after-a-pause) |
| *Believe the energy counter over a charger that says it is not charging* (`charging_evidence_from_energy`) | A charger reporting "plugged in" is treated as charging while its session energy keeps rising (seen after a reboot) | `depow_v2` and `generic_v1` only. A charge that ends in the same state can read as charging for up to 10 minutes. Needs a reload |
| *Estimate the power from the current setpoint when the charger reports none* (`estimate_power_from_setpoint`) | Shows setpoint x voltage while charging instead of 0 W | `afyeev_v1` chargers that report no power (the Andalung). An **upper bound**, flagged `estimated` on the power sensors |
| *Use the setpoint's power when the charger's readings stay frozen* (`stale_readings_use_setpoint_s`, seconds, `0` = off) | The surplus regulation takes setpoint x line voltage as the car's draw once a charge shows no new reading for that long | An **upper bound**: it can make the surplus look larger than it is, so some of the charge comes from the grid. The protection caps never use it. [Readings that stay frozen](#readings-that-stay-frozen) |
| *Regulate on the protection limits alone* (`cap_only_regulation`) | With surplus mode off, climbs back to the highest current the load-balancing and inverter caps allow | The current follows your caps, so they must be right. [Regulating on the limits alone](#regulating-on-the-limits-alone) |
| *Start charging at the highest available current* (`cap_only_start_at_max_current`) | A charge starts at the highest current the caps allow instead of climbing from the minimum | A first burst at full current: check your circuit rating (`max_charge_current_a`) first |
| *Keep charging at the minimum current when the surplus is too small* (`surplus_stay_at_min_current`) | A charge carries on at the minimum current instead of stopping | **Imports the difference from the grid.** Set the stop threshold to what you accept to import. [Surplus mode](#surplus-mode) |
| *Also charge from the grid during off-peak hours* (`surplus_charge_in_off_peak`) | In surplus mode, an off-peak window also drives a grid charge | It charges from the grid by design. [Off-peak hours](#off-peak-hours-and-departure-time) |
| *Hold the charging current from the battery* (`surplus_hold_from_battery`) | While the battery is above its low threshold, a running charge is held at the highest current the caps allow | Needs the battery SOC sensor; **draws on the house battery** (bounded by its discharge budget when a net-discharge sensor is set) |
| *Split session energy between grid, solar and house battery* (`self_consumption_split`) | Session cost prices only the grid share at the tariff | Needs the grid (and battery) sensor. [Session history and cost](#session-history-and-cost) |
| *Enable solar surplus mode* (`surplus_mode_enabled`) | The surplus regulation itself | Needs the grid power sensor. [Surplus mode](#surplus-mode) |

### Features that start when you set a sensor or a number

| Option (`key`) | What it starts | Section |
|---|---|---|
| *Charger power sensor* (`ev_power_sensor_entity_id`) | Reads the charger's power live from a meter on its line, for modules that serve a 10-minute-old cache | [Readings that stay frozen](#readings-that-stay-frozen) |
| *Maximum house power for load balancing* (`max_house_power_w`, `0` = off) | The load-balancing cap | [Load balancing](#load-balancing) |
| *Maximum measured-load power* (`max_inverter_power_w`, `0` = off) with the *total-load sensor* | The inverter output cap | [Inverter output limit](#inverter-output-limit) |
| *Entities announcing a large load* (`load_reservations`) | The current is lowered before the meter shows a hob or an oven | [Reacting before the meter moves](#reacting-before-the-meter-moves) |
| *External charge-allowed sensor* | Blocks charging entirely while the sensor says no | [Blocking charging on an external condition](#blocking-charging-on-an-external-condition) |
| *Off-peak windows* or *off-peak sensor*, *critical peak sensor* | Waits for off-peak hours; the critical peak removes the departure override | [Off-peak hours and departure time](#off-peak-hours-and-departure-time) |
| *Departure time* and *energy needed by departure* | A deadline that overrides the off-peak wait | [Off-peak hours and departure time](#off-peak-hours-and-departure-time) |
| *Prices* (`off_peak_price`, `peak_price`) or *price sensor* | Cost of each session | [Session history and cost](#session-history-and-cost) |
| *Potential curtailed power sensor* | The `zero_injection` regulation | [Surplus mode](#surplus-mode) |
| *Battery SOC sensor*, *net discharge sensor*, *1 h solar forecast sensor* | The battery gate, the discharge guard and the forecast anti-drop guard | [Surplus mode](#surplus-mode) |
| *Vehicles* (`vehicles`) | Per-car energy tracking | [Per-vehicle energy tracking](#per-vehicle-energy-tracking) |

---

## Options

| Option | Purpose |
|---|---|
| `scan_interval` | Polling interval, seconds |
| `charger_profile` / `charger_profile_json` | DP mapping (`depow_v2`, `generic_v1`, `qccdz_v1`, `feyree_v1`, `afyeev_v1`, or `custom_json`); the custom JSON overrides, validated on save. A wrong profile raises a repair notice that offers the matching one |
| `continuous_current` | 1 A steps (default **on**) |
| `stop_resending_unanswered_start` | Stop re-sending the start command after 90 s to a car that does not answer (#105); the decision reason reads `vehicle_not_responding`. **On by default for a charger that does not report DP 140** (#165), off for the others; a value you set always wins |
| `charging_evidence_from_energy` | Experimental, off by default (#107): on `depow_v2` / `generic_v1`, treat a charger that reports "not charging" as charging while its session energy keeps rising (seen after a reboot). A charge that ends in the same state can read as charging for up to 10 minutes. Needs a reload |
| `estimate_power_from_setpoint` | Experimental, off by default (#139): on `afyeev_v1` chargers that report no power while the car charges (the Andalung), show the current setpoint times 230 V while charging instead of 0 (times the number of phases of *Installation phases*). The power sensors get an `estimated` attribute. It is an upper bound, not a measurement: a car may draw less than it is offered. A power the charger does report is never replaced |
| `max_charge_current_a` / `min_charge_current_a` | Your circuit's rating; `0` uses the charger's. On the `qccdz_v1` and `afyeev_v1` profiles the charger reports no limit of its own, so `0` means 16 A and a higher value (up to 32) raises it for a 32 A unit |
| `installation_phases` | `1` or `3`; scales every watts-to-amps conversion (surplus target, both protection caps) |
| `max_inverter_power_w` / `total_load_sensor_entity_id` | Cap total load under a hybrid inverter's rating; `0` disables |
| `cap_only_regulation` | With surplus mode off, climb back to the highest current the protection caps allow and restart after a no-headroom stop (default off) |
| `ev_power_sensor_entity_id` | Optional power sensor (W or kW) on the **charger's own line**, read live by the regulation and the protection caps in place of the charger's figure, for modules that serve a 10-minute-old cache (#35). See [Readings that stay frozen](#readings-that-stay-frozen) |
| `stale_readings_use_setpoint_s` | Off by default (`0`). After this many seconds (60 to 3600, 180 is a good start) without any new reading during a charge, the regulation takes setpoint x line voltage as the car's draw. An **upper bound**: it can overstate the surplus. The line sensor above wins when both are set |
| `external_charge_allowed_sensor_entity_id`, `external_charge_allowed_sensor_inverted` | Optional binary_sensor/input_boolean gate; blocks charging entirely, even `force_charge_for`, when it says no |
| `vehicles` | Comma-separated car names; enables per-vehicle tracking |
| `max_house_power_w` | Subscribed power for load balancing; `0` disables it |
| `off_peak_windows` | `22:00-06:00, 12:30-14:30`; empty charges at any hour |
| `off_peak_sensor_entity_id`, `off_peak_sensor_inverted` | Optional binary_sensor/input_boolean; authoritative over `off_peak_windows` for scheduling when set |
| `departure_time` / `departure_energy_kwh` | Deadline that overrides the off-peak wait |
| `critical_peak_sensor_entity_id`, `critical_peak_sensor_inverted` | Optional binary_sensor/input_boolean; when on during peak hours, suppresses the departure-deadline override above |
| `off_peak_price` / `peak_price` | Price per kWh, between -100 and 100 (a negative price is allowed); enables session cost estimation |
| `price_sensor_entity_id` | Optional sensor holding the price per kWh right now (Tempo, dynamic tariff). Each kWh is priced at its value when drawn; once set, replaces `off_peak_price` / `peak_price` |
| `self_consumption_split` | Off by default. Splits session energy between grid, solar and house battery from the grid (and battery) sensor; only the grid share is priced at the tariff |
| `self_consumption_price` | Price per kWh of the solar and battery shares when the split is on: 0 by default, or your feed-in tariff |
| `surplus_mode_enabled` | Master switch for surplus mode |
| `surplus_sensor_entity_id`, `surplus_sensor_inverted` | Grid power sensor and its sign |
| `surplus_start_threshold_w`, `surplus_stop_threshold_w` | Start/stop thresholds |
| `surplus_restart_lock_min` | Minutes to wait after a surplus stop before the next surplus start (default 5, 0 = none). Bounds the contactor cycles when the surplus hovers around the threshold (#75) |
| `surplus_stay_at_min_current` | Off by default. When on, a charge that the surplus can no longer pay for carries on at the minimum current instead of stopping, and a charge can start on a surplus below the minimum current; the difference is imported from the grid. It still stops when the surplus falls to the stop threshold, so set that threshold to what you accept to import (for instance equal to the start threshold). The battery floor, session limits and a pause also stop it (#75, #72) |
| `surplus_charge_in_off_peak` | Off by default. When on, an off-peak window also drives a grid charge in surplus mode, with or without a battery sensor; outside the window the surplus rules again (#43) |
| `surplus_curtailment_sensor_entity_id`, `surplus_curtailment_sensor_inverted` | Optional, enables `zero_injection` |
| `surplus_battery_soc_sensor_entity_id` | Optional battery SOC |
| `surplus_battery_soc_high_threshold_pct`, `surplus_battery_soc_low_threshold_pct` | Battery hysteresis |
| `surplus_battery_net_discharge_sensor_entity_id`, `surplus_battery_net_discharge_sensor_inverted` | Optional discharge guard. The sensor reads **positive while the battery discharges** (negative, charging, counts as 0); tick the invert option if yours goes negative when discharging |
| `surplus_allow_battery_discharge_for_ev` / `surplus_max_battery_discharge_for_ev_w` | Battery budget for the EV |
| `surplus_hold_from_battery` | Off by default; needs the battery SOC sensor. While the battery is above the low threshold, a running charge is walked up to the highest current the protection caps allow and held there, instead of following the grid meter — for inverters that do not zero the meter by themselves while they discharge. With a net-discharge sensor it is also bounded by the battery budget above (`ev − grid − discharge + budget`); without one it only stops at the low threshold, so set both. A charge is still *started* by surplus. At the low threshold the off-peak fallback or the battery stop takes over as before (#50) |
| `surplus_forecast_sensor_entity_id` | Optional 1 h solar forecast (a power sensor in W or kW, or the energy of the next hour in Wh or kWh, e.g. "next hour"), anti-drop guard: 65 % live surplus + 35 % forecast, 180 s smoothing, 500 W drop guard |

## Services

All of them take an optional `entry_id`, which is only needed if you have more
than one charger.

### `force_charge_for`

Charge at full rate for a set time, ignoring surplus regulation — the "I need to
leave in an hour" button.

```yaml
action: tuya_ev_charger.force_charge_for
data:
  duration_minutes: 60
  current_a: 16 # optional; the maximum available current if omitted
```

### `pause_surplus`

Suspend surplus regulation for a while without turning the mode off, so it
resumes by itself. Useful before running the oven, or while testing.

```yaml
action: tuya_ev_charger.pause_surplus
data:
  duration_minutes: 30
```

### `set_surplus_profile`

Switch between `eco`, `balanced` and `fast` — the same thing
`select.surplus_profile` does, callable from an automation.

```yaml
action: tuya_ev_charger.set_surplus_profile
data:
  profile: eco
```

### `set_vehicle_energy`

Correct a per-vehicle total. Attribution depends on `select.active_vehicle`
being right *at the time of the charge*, so a forgotten switch credits the wrong
car; this is how you fix it after the fact.

```yaml
action: tuya_ev_charger.set_vehicle_energy
data:
  vehicle: Zoe # must match a name in the `vehicles` option
  energy_kwh: 412.5
```

### `dry_run_surplus`

Asks what surplus regulation *would* do right now, and writes nothing to the
charger. The answer names the gate that decided, the gates that declined before
it, and every figure weighed — surplus, thresholds, protection caps, the current
ladder.

```yaml
action: tuya_ev_charger.dry_run_surplus
```

The report arrives as a persistent notification and on the event bus as
`tuya_ev_charger_dry_run_surplus`. **Attach it when reporting that surplus mode
will not start** — it turns "it doesn't work" into a reproducible scenario.

It is genuinely side-effect free: the regulation's timers are copied before the
question is asked, so calling it cannot consume a start delay or nudge the solar
forecast average.

### `reconnect`

Connects to the charger now instead of at the next retry. A charger that is switched off when idle
leaves its entry waiting, and Home Assistant spaces its retries further apart after each failure, up to
10 minutes on recent versions; this skips the wait.

```yaml
action: tuya_ev_charger.reconnect
data: {}   # entry_id is only needed with several chargers
```

It reloads an entry that is waiting for its charger, polls a loaded entry whose last poll failed,
and does nothing when the charger is already connected, so it is safe to call repeatedly. Unlike
the other actions it also reaches an entry that is not loaded.

```yaml
# Charger on its own VLAN, with a power sensor (a clamp) on its supply line.
automation:
  - alias: Connect the charger when it powers up
    triggers:
      - trigger: numeric_state
        entity_id: sensor.charger_line_power
        above: 2
    actions:
      - action: tuya_ev_charger.reconnect
```

### `release_connection`

Hands the charger's single local connection to another client for a while — the
Smart Life app, or `tinytuya` for a DP dump — then takes it back on its own.

```yaml
action: tuya_ev_charger.release_connection
data:
  duration_minutes: 10
```

The socket is closed, not merely idled: an open socket holds the slot even when
nothing is read from it. Entities keep their last values rather than going
unavailable, because the charger is not faulty, it is lent out. `0` minutes
resumes immediately.

Before this, using the phone app meant disabling the whole integration.

### `profile_assistant`

Dumps what the charger actually reports, suggests a DP profile and, for a layout
no built-in profile fits, says what it could propose. Set `apply: true` to apply
the suggestion. The report is posted as a persistent notification and fired on the
event bus as `tuya_ev_charger_profile_assistant` — **attach it when opening an
issue about an unsupported model**, together with the charger's
[Thing Model](#the-chargers-official-data-point-list-tuya-thing-model) when you can.

The `proposed_mapping` part of the report is one of three things:

| `kind` | Meaning |
|---|---|
| `builtin` | A built-in profile fits: nothing to map |
| `custom_json` | The charger uses the DP 102-style layout with other DP numbers. `charger_profile_json` holds a **draft** to paste into the `charger_profile_json` option (profile `custom_json`). A role with zero or several candidate DPs is left out (`missing_roles`) and keeps the `depow_v2` number. Check it against the app before relying on it |
| `draft_only` | Plain scalar DPs that no built-in decoder reads. A custom mapping cannot help here: it renames DPs but does not change how their values are decoded. Only the DPs that look like the status, the setpoint and the on/off flag are listed, as evidence for a new profile |

```yaml
action: tuya_ev_charger.profile_assistant
data:
  apply: false
```

---

## Session history and cost

The charger remembers exactly **one** session: DP 105 is overwritten by the
next. "How much did I charge last month" is therefore unanswerable from the
device itself.

Each completed session is now logged as it is announced, with its duration,
energy, off-peak/peak energy, the vehicle it was attributed to, and its cost.
The last 60 are kept.

**Upgrading from 2.27 or earlier.** The cost sensors now have Home Assistant's
monetary class and use the currency set in Home Assistant's general settings, so
Home Assistant may offer to fix the unit of their long-term statistics. The
attributes `off_peak_minutes` and `peak_minutes` of `sensor.last_session_cost`
are replaced by `off_peak_kwh` and `peak_kwh`: update any template that read
them. Sessions logged before 2.28 keep their minutes in the log and show no
tariff energy.

Four entities:

- `sensor.current_session_cost` — cost of the session in progress, growing as
  the car charges, with its off-peak/peak energy as attributes. Back to 0 once
  the session is logged. Unavailable until a price is set.
- `sensor.last_session_cost` — cost of the most recent session, with the
  breakdown as attributes (`off_peak_kwh`, `peak_kwh`, `estimated`). Unavailable
  until a price is set.
- `sensor.total_cost` (*Total charging cost*) — what the charger has cost since
  this sensor was added, across sessions. It only ever grows, so it is the one to
  feed a `utility_meter` for a monthly cost: `current_session_cost` falls back to
  0 when the session is logged and can miss the session's last increment on a
  charger whose energy counter moves in steps (AFYEEV). Unavailable until a
  price is set.
- `sensor.session_count` — how many sessions are on record, with the whole log,
  total energy and total cost as attributes. **Disabled by default**, since its
  attributes are large.

Set **Off-peak price per kWh** and **Peak price per kWh** to enable costing. One
of the two is enough for a flat tariff. With both at `0` the cost is reported as
*unknown* rather than as `0` — a sensor showing 0 € for every session reads as a
working meter reporting free electricity. A **negative** price (some tariffs pay
you to consume at certain hours) is accepted and costed, so a session can show a
negative cost, meaning a gain.

Each logged session is also fired on the event bus as
`tuya_ev_charger_session_ended`, with its result: `ended_at`, `duration_s`,
`charging_s`, `energy_kwh`, `off_peak_kwh`, `peak_kwh` (and `solar_kwh`,
`battery_kwh` with the split on), `cost`, `estimated`, `vehicle`, plus
`entry_id` and `entry_title`. For a summary once the car is unplugged:

```yaml
triggers:
  - trigger: event
    event_type: tuya_ev_charger_session_ended
actions:
  - action: notify.mobile_app_my_phone
    data:
      message: >-
        {{ trigger.event.data.vehicle or 'Car' }}:
        {{ trigger.event.data.energy_kwh }} kWh,
        {{ trigger.event.data.cost | round(2) }} EUR
```

**The cost is metered as the energy flows.** On every poll, the increase of the
charger's own session energy is priced at the rate in force at that moment: the
price sensor if one is set, otherwise the off-peak or peak price from the
off-peak sensor or windows. A pause and restart inside a session (a car that
tops up after 06:00, a surplus stop) changes nothing; a counter back to zero
starts a new session. The tally survives a Home Assistant restart, and the
energy drawn while Home Assistant was down is priced at the rate in force when
it comes back.

Two cases are reconstructed instead, and flagged `estimated: true`: a session
the integration never saw charging (Home Assistant down throughout), which is
priced from the session's wall-clock window and **Off-peak windows** as before;
and a session whose energy the meter only partly saw, where the missing part is
priced at the current rate.

**Solar and house battery (opt-in).** With **Split session energy between grid,
solar and house battery** on, each poll's energy is split using the grid sensor
(and the battery discharge sensor, if set), treating the car as the last load in
the house: it takes the grid power the house is importing at that moment, then
what the house battery is discharging, and the rest is solar that would
otherwise have been exported. Only the grid share is priced at the tariff; the
solar and battery shares are priced at **Self-consumed price per kWh**, 0 by
default, or your feed-in tariff if you sell your surplus (charging the car
forgoes it). The attributes then add `grid_kwh`, `solar_kwh`, `battery_kwh` and
`self_consumption` (%). Off by default: it lowers the cost shown, and it is an
estimate, since the grid sensor is sampled once per poll and the battery's own
origin (solar or off-peak grid) is unknown. With a solar router that holds the
injection at 0 W (#56), energy the car takes from the router counts as solar,
which is what the meter sees.

---

## Device triggers

In the automation editor, pick the charger as a device and these appear directly
— no need to know which sensor holds the state or what its values are called:

| Trigger | Fires when |
|---|---|
| Started charging | status → `charging` |
| Finished charging | status → `charged` |
| Reported a fault | status → `fault` |
| A cable was plugged in | status → `plugged_in` |
| Unplugged while charging | status `charging` → `idle` |

The last one is a *transition*, not a state, which is why it is worth exposing:
an interrupted charge is otherwise indistinguishable from a normal finish
without knowing the internal vocabulary.

---

## Blueprints

Three automation blueprints ship in
[`blueprints/automation/tuya_ev_charger/`](blueprints/automation/tuya_ev_charger):

| Blueprint | What it does |
|---|---|
| `charge_notifications.yaml` | Notify on charge complete, on a fault, and on an unplug mid-charge |
| `night_charge.yaml` | Start and stop on a schedule, only when a car is plugged in |
| `vehicle_from_presence.yaml` | Set `select.active_vehicle` from a tracker, so energy lands on the right car |

Copy them into `config/blueprints/automation/tuya_ev_charger/` and reload
automations, or import them by URL from **Settings → Automations → Blueprints →
Import**.

`night_charge.yaml` overlaps with the built-in off-peak windows on purpose: use
the option for a fixed schedule, the blueprint when the schedule has to depend
on something else (a Tempo colour, a calendar, the day of the week).

## Lovelace

A dedicated card is available: **[Tuya EV Charger Card](https://github.com/lachand/tuya-ev-charger-card)**.
Install it through HACS as a *Lovelace* custom repository — it is a separate
frontend plugin, not part of this integration.

A simplified YAML example is also provided: `lovelace/charge_intelligente.yaml`.

The card lives in this repository as a git submodule for development. If you
cloned before checking it out:

```bash
git submodule update --init
```

---

## Troubleshooting

**The current climbs, then stops at a plateau, or the power and current look frozen.** Open
`sensor.connection_health`: if `readings_stale` is `true` during a charge, the charger's module
is serving a cache that refreshes about every 10 minutes. Nothing the integration sends makes
it refresh. Add a power sensor on the charger's line (`ev_power_sensor_entity_id`), or turn on the
estimate from the setpoint (`stale_readings_use_setpoint_s`, 180 to start) and read its
limits first: [Readings that stay frozen](#readings-that-stay-frozen).

**The charger beeps every few seconds with the car plugged in and idle.** A charger that does not
report DP 140 shows a charge only once the car draws current, so the start was re-sent every cycle
and each write beeps (#165). Since 2.29.1 the integration stops after 90 s on such a charger; on an
older version, tick *Stop re-sending the start command to a car that does not answer* under
*Charger and polling*. See [The car does not resume after a pause](#the-car-does-not-resume-after-a-pause).

A diagnostic script is included: `tools/tuya_autodetect_test.py`. Run it on a
machine on the same network as the charger.

```bash
python3 -m venv /tmp/ttv && /tmp/ttv/bin/pip install tinytuya
/tmp/ttv/bin/python tools/tuya_autodetect_test.py --scantime 30
```

To record how a charger's data points evolve (which DP moves when you start a
charge or change the current, and whether it refreshes its values at all), use
`tools/capture_dps.py` with the integration stopped, as the charger accepts one
local connection at a time:

```bash
/tmp/ttv/bin/python tools/capture_dps.py --device-id <gwId> --host <ip> \
    --local-key <key> --version 3.5 --duration 600 --out capture.jsonl
```

It prints what changed at each read and a per-DP count at the end. The local key
is never printed or written.

It scans for Tuya devices, reports each one's IP, protocol version and MAC, and
**tests the control port (6668)**. Useful flags:

- `--device-id <gwId>` — check that a specific charger is reachable
- `--local-key <key>` — perform a real status read and print the grid voltage
- `--config-entries <path/to/.storage/core.config_entries>` — cross-check what
  Home Assistant has stored against what is actually on the network

Common outcomes:

| Symptom | Meaning |
|---|---|
| No Tuya device found | Charger offline, or you are not on its subnet (UDP broadcast does not cross VLANs/repeaters) |
| Found, but port 6668 **refused** | Something else holds the charger's single local connection (Smart Life app, another Tuya/LocalTuya integration), or the charger is on an isolated AP |
| Found, port open, read fails | Wrong `local_key` or protocol version |
| Stored `device_id` looks like an IP | Entry created by an old buggy scan — re-add the charger |

A Tuya charger accepts **only one local connection at a time**. If Home
Assistant cannot connect, make sure no other integration or app is holding it.

### The car does not resume after a pause

Some cars go to sleep once a charge has been paused for a few minutes and then
ignore the charger's start command — reported on Stellantis e-CMP cars (Peugeot
e-208 / e-2008, Opel Corsa-e). The charger shows the car plugged in, not charging. On a
charger that does not report DP 140, the integration used to re-send the start
every cycle, and the charger beeped on every attempt.

> [!IMPORTANT]
> The option *Stop re-sending the start command to a car that does not answer*, under
> *Charger and polling*, is **on by default on a charger that does not report DP 140**
> (since 2.29.1, #165): that is the charger that beeps on every attempt. On a charger that
> reports DP 140 it stays **off** until you tick it. A value you have saved always wins, so
> **unticking it brings back the previous behaviour**: the start is re-sent every cycle. Not
> sure whether yours reports DP 140? Turn on the debug log: it says *DP 140 is not reported by
> this charger* when it does not.

With it on, the start is re-sent for 90 s at most. After that,
`sensor.surplus_last_decision_reason` reads **`vehicle_not_responding`** and the
command is left alone: the charger stays authorised, so a car that wakes up on
its own (unlocked, say) starts charging without help. A new 90 s series starts
after a charge, an unplug, a new forced charge, a write from the charge session
switch, a press on *Reboot charger* / *Ready to charge*, or once regulation has
not wanted a start for 10 min (a long cloud, the next off-peak window).

What wakes such a car is an interruption of the pilot signal, which a charger
reboot provides. Two automations can do it on that reason, **once** until the
car has charged or been unplugged: a car that is full, or at its charge limit,
does not answer either, and must not get the charger rebooted again and again.

First create a toggle helper (*Settings > Devices & services > Helpers*) with
the entity ID `input_boolean.<charger>_wake_reboot_done`. Then reboot once:

```yaml
alias: EV - wake the car with a charger reboot
mode: single
triggers:
  - trigger: state
    entity_id: sensor.<charger>_surplus_last_decision_reason
    to: vehicle_not_responding
conditions:
  - condition: state
    entity_id: input_boolean.<charger>_wake_reboot_done
    state: "off"
actions:
  # Set first, so that a failed press does not leave the way open for a loop.
  - action: input_boolean.turn_on
    target:
      entity_id: input_boolean.<charger>_wake_reboot_done
  - action: button.press
    target:
      entity_id: button.<charger>_reboot_charger
  # With `mode: single`, at most one reboot every 30 min, even if the toggle is
  # cleared by mistake.
  - delay: "00:30:00"
```

And allow the next reboot once the car charges, or has been gone for 5 min:

```yaml
alias: EV - allow the next wake-up reboot
mode: single
triggers:
  - trigger: state
    entity_id: sensor.<charger>_evcc_status
    to: "C"
  # Held, so that a passing "A" (no vehicle) does not reopen the loop.
  - trigger: state
    entity_id: sensor.<charger>_evcc_status
    to: "A"
    for: "00:05:00"
actions:
  - action: input_boolean.turn_off
    target:
      entity_id: input_boolean.<charger>_wake_reboot_done
```

`sensor.<charger>_evcc_status` is a diagnostic entity. An unplug shorter than
5 min with no charge afterwards leaves the toggle on; turn it off by hand. A
car plugged in again and not answering within 30 min of a reboot gets none: that
trigger is dropped during the delay, and the steady reason does not raise it
again. Reboot by hand.

Caveats: a reboot resets the charger's own energy counter, and the recovery by
reboot has been observed on a single charger/car pair (`depow_v2`,
single-phase, Peugeot e-2008). These automations have not been run on that
hardware, and what `evcc_status` reads while a car sleeps or the charger reboots
has not been recorded: an `A` lasting 5 min with the car still plugged in clears
the toggle by mistake, and if it recurs after every reboot only the delay limits
them, to one every 30 min. Try it while you can watch the car before relying on it.

---

## Compatibility

Search this page (Ctrl+F) for your charger's name, its model code (`deM2E11B075A`),
its Tuya product id or its firmware: they are written out in the table below.

| Status | Meaning |
|---|---|
| ✅ **Full** | Confirmed on a real charger: control, live readings and session data work |
| 🟡 **Partial** | Works, with a limit listed in the *Limits* column |
| 🧪 **Reported** | A user reports it works, or a fix is shipped, and the result is not confirmed yet |
| ❌ **Not supported** | No profile yet. It needs a DP capture, see [below](#a-charger-that-is-not-listed) |

### Supported chargers

<!-- compat:supported:start -->
| Charger | Tuya reference | Firmware | Profile | Status | Works | Limits | Refs |
|---|---|---|---|---|---|---|---|
| dé Portable EV Charger 3.5 kW, single-phase (`de-portable-ev-charger-3-5kw-v2`) | DP 102 JSON blob | — | `depow_v2` | ✅ Full | Everything: start/stop, setpoint, power, current, voltage, energy, schedule, NFC | — | reference device |
| dé Mobile Wallbox 11 kW, 3-phase (CEE 16 A) | DP 102 JSON blob | — | `depow_v2` | ✅ Full | As above, with L1/L2/L3 | — |  |
| Other Tuya chargers with the same DP layout | protocol 3.3 / 3.4 / 3.5, DP 101–189 | — | `depow_v2` or `generic_v1` | 🧪 Reported | Same as above | Not tested model by model |  |
| dé Portable EV Charger 3.5 / 3.7 kW | category `qccdz`, no DP 102 | 1.1.25+ | `qccdz_v1` | 🟡 Partial | Power, current, voltage, session energy, status, temperature, faults, on/off, setpoint, plug-in action (DP 36) | Schedule and NFC are not mapped | #46 |
| dé Portable EV Charger 11 kW, 3-phase (`deM2E11B075A`) | `qccdz`, product id `c8kwhktwaulxfb9c` | 2.1.27-EU | `qccdz_v1` | 🧪 Reported | Same as the line above, plus total power | The charger reports one phase's voltage and current only: L2/L3 mirror L1 (balanced load assumed). Set *Installation phases* to 3. Pick `qccdz_v1`, not the default `depow_v2` | #115, #45 |
| dé Portable EV Charger 11 kW, 3-phase | `qccdz` | 2.1.26-E | `qccdz_v1` | 🧪 Reported | Same as the line above | Same limit | #45 |
| dé EV Charger Wallbox 7.4 kW V2 (`deWB07B07BAU`, single-phase) | DP 102 JSON blob | 7.x | `depow_v2` | 🟡 Partial | Start/stop, current setpoint | The Wi-Fi module refreshes DP 102 only about every **10 minutes** unless the Tuya app is open (a Tuya platform log quota, confirmed with the vendor; the charger's own screen is live). Put a meter on the charger's line (Shelly Pro EM, ESP32, ...) and set it as the **Charger power sensor** option: the regulation then reads it live. Without one, the option *Use the setpoint's power when the charger's readings stay frozen* estimates the draw from the setpoint (an upper bound). See *Readings that stay frozen* | #35 |
| Feyree portable charger, 3-phase (`ebdm8ax35pgodi2s`) | `qccdz`, product id `ebdm8ax35pgodi2s` | — | `feyree_v1` | 🧪 Reported | Per-phase voltage and current, power (V × A), energy, temperature, setpoint, start/stop, faults | Schedule and NFC are not mapped | #98 |
| Kolanky F4-11KWAPP5M, 11 kW three-phase | `qccdz`, product id `7bvgooyjhiua1yyq` | — | `feyree_v1` | 🧪 Reported | Voltage (whole volts) and current of one phase, total power from DP 109, energy, setpoint, start/stop | Reports a single phase's voltage and current only, so the other two are not shown; the total power is the charger's own reading, in steps of 0.1 kW | #136 |
| AFYEEV single-phase charger, 16 A | DP 3 `charger_*` states, DP 4, DP 18; no DP 102 | 2.0.0 | `afyeev_v1` | 🧪 Reported | Start/stop, current setpoint, status, temperature, faults, power, session energy and cost once a session has ended | Power is a whole number of kW (the integer part) and there is no voltage, current or per-phase value, so use an external meter for surplus regulation. The session energy (DP 25) only appears when a session ends, and resets to 0 about six hours later; the lifetime energy (DP 1) moves in steps about every half hour, so the session figures follow those steps. A stop sent by the integration reads as paused; a stop from the app or a car that is full reads as charged and closes the session (the charger gives the same state and switches DP 18 off itself). The app's delayed charging sets DP 14 (`charge_delay`) and DP 28; the integration does not write them, and whether the delay overrides its commands is untested. Based on a full night's capture | #110 |
| Andalung portable charger, 16 A single phase | Same DP 3 `charger_*` layout as the AFYEEV; Tuya standard instruction set `work_state`, `charge_cur_set`, `switch` | SW 1.6.6 | `afyeev_v1` | 🧪 Reported | Start/stop, current setpoint, status, temperature | No voltage, no current, no energy counter, and the power DP (DP 9) stayed at 0 while the car drew 10 A in the first capture (the AFYEEV's takes about 90 s to move). The Tuya cloud's own specification lists none of them either. The "Estimate the power from the current setpoint" option shows the setpoint times 230 V while charging, flagged `estimated`. The charger reports `generic_v1` at setup: select `afyeev_v1` in the options | #139 |
| depow_v2 charger, firmware 2.9.3 | DP 102 JSON blob | 2.9.3 | `depow_v2` | 🧪 Reported | Setpoint changes reach the charger; while charging, DP 102 is live (it changes every 60 s on a direct read) | At rest the module refreshes its readings rarely (the temperature moved about once an hour), so they look stale: the module serves cached values, as in #35. `UPDATEDPS` does not change that (tested). A write seems to make it report once, which `tools/capture_dps.py --write-188-every` is meant to confirm. Use the **Charger power sensor** option (a meter on the charger's line) for live power, or the frozen-readings estimate (see *Readings that stay frozen*). The first write after hours of sleep is dropped by the waking charger, so the integration sends it a second time | #118 |
<!-- compat:supported:end -->

### Not supported yet

<!-- compat:not-supported:start -->
| Charger | Tuya reference | What is known | What is needed | Refs |
|---|---|---|---|---|
| WityPower 7.4 kW | `qccdz`, firmware V2.12.0 | Same family as `qccdz_v1`, power reported in watts on another DP | A capture taken while charging | #95 |
| Lectron Wi-Fi EV Charger | Tuya 3.5 | The local key is held by the vendor's own app | A Smart Life / Tuya account that owns the device | #91 |
<!-- compat:not-supported:end -->

### What each profile reads

<!-- compat:matrix:start -->
| | `depow_v2` / `generic_v1` | `qccdz_v1` | `feyree_v1` | `afyeev_v1` |
|---|---|---|---|---|
| Start / stop, current setpoint | ✅ | ✅ | ✅ | ✅ |
| Power, current, voltage | ✅ | ✅ | ✅ (power derived from V × A) | power only, in whole kW |
| Per-phase values (L1/L2/L3) | ✅ | one phase measured (L2/L3 mirror L1 when the total power matches three phases) | ✅ | ❌ |
| Session energy | ✅ | ✅ | ✅ | at the end of a session |
| Temperature, faults | ✅ | ✅ | ✅ | ✅ |
| Schedule, NFC | ✅ | ❌ | ❌ | ❌ |
<!-- compat:matrix:end -->

### How the profile is chosen

- **When you add a charger**, the integration reads its data points once. If the
  *Charger profile* field was left on the default (`depow_v2`) and the DPs plainly
  belong to another built-in layout (`qccdz_v1`, `feyree_v1`, `afyeev_v1`), that profile is used,
  and the choice is logged. A profile you picked yourself is never overridden, and a
  charger that matches nothing known keeps the one you selected.
- **Afterwards**, if the charger answers but nothing is decoded for a few minutes,
  a repair notice points at the profile assistant.
- **A charger added before this existed** keeps the profile it was set up with:
  run the [profile assistant](#profile_assistant), or change it under *Configure*.

### A charger that is not listed

Run the [profile assistant](#profile_assistant): it suggests a built-in profile and,
when the layout is a renumbered DP 102 one, a draft `charger_profile_json`. Otherwise
supply a custom mapping yourself with `charger_profile_json`. To get the charger
supported natively, open a
[device report](https://github.com/lachand/EV_charger/issues/new?template=device_report.yml)
with a DP dump taken **while charging**, made with
[`tools/capture_dps.py`](tools/capture_dps.py) (the local key is never printed or
written). The tables above are updated from those reports; they are rendered from
[`docs/compatible-chargers.json`](docs/compatible-chargers.json) by `tools/compat_table.py`.

### The charger's official data point list (Tuya Thing Model)

A DP dump gives values; it does not say what a DP *means*. Tuya publishes that for every
product as its **Thing Model**: the code, type, range, enum values and read/write access of
each data point, including the vendor-specific ones. For a charger that is unsupported or only
partly supported (a value missing, a wrong scale, a status that is not recognised), **attach it
to the device report**: it is often what turns a guess into a profile (it did for the
`qccdz_v1` profile, #46).

You need the Tuya IoT cloud project from [step 2 of the setup](#2-fetch-credentials-from-tuya-cloud-no-manual-copying)
with your app account linked:

1. On <https://iot.tuya.com>, open **Cloud → API Explorer**.
2. Under **Device Management**, pick **Query Things Data Model**.
3. Paste the charger's device ID (Cloud → Devices, or the device page in Home Assistant) and
   run it. Copy the JSON from the response.

**If the integration holds your Tuya cloud credentials** (you set the charger up with *Fetch
credentials from Tuya Cloud*, or filled the optional fields of the reconfigure form), you have
nothing to do: the **diagnostics download** and the
[`profile_assistant`](#profile_assistant) report fetch the model themselves and add a
`thing_model` section. It lists every data point, and compares it with what your charger
reports: the DPs the charger sends that the model does not describe, the DPs the model describes
that the charger never reports, and any value outside the model's own range. The request is
read-only, the diagnostics do not wait for it more than 30 s, and a failure (expired trial
project, API service not subscribed) is written in the section instead of breaking the download.

The model describes the product on Tuya's side, not what your firmware really sends locally:
compare it with a dump taken while charging, and note where they differ. It holds no key or
password, but **do not post your device ID** (it appears in the request, not in the response).
The model of a product is the same for every unit, so it is also safe to share.

## HACS compatibility

Repository side: description and valid topics. Integration side: valid
`hacs.json` keys, `issue_tracker` in `manifest.json`, and manifest keys sorted
(`domain`, `name`, then alphabetical).

The icon and logo live in [`custom_components/tuya_ev_charger/brand/`](custom_components/tuya_ev_charger/brand).
Since Home Assistant **2026.3**, an integration serves its own brand images from
there, taking priority over the central CDN, so no submission to the
[home-assistant/brands](https://github.com/home-assistant/brands) repo is
needed. On Home Assistant older than 2026.3 the icon falls back to the CDN, where
this integration is not registered, so no icon is shown.

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) — it says what gets merged, what does
not, and why. [CHANGELOG.md](CHANGELOG.md) summarises each release;
[docs/ROADMAP.md](docs/ROADMAP.md) records what is planned and what was
deliberately dropped.

Reporting an unsupported charger? The **Unsupported or misbehaving charger**
issue template asks for the three things every previous report has needed a
follow-up to obtain.

### Contributors

Everyone whose code, translation or documentation was merged:

- [@BTexier](https://github.com/BTexier): the `qccdz_v1` profile for dé firmwares
  without DP 102 (#58, merged as #62), the qccdz session log (#68) and stop
  status (#67), the price sensor (#70), the diagnostics fix (#66), logging a
  session a restart caught mid-charge (#87), metering the session cost as the
  energy flows (#88), the optional grid/solar/battery split (#89), the
  `tuya_ev_charger_session_ended` event (#90) and the qccdz plug-in action,
  DP 36 (#109).
- [@rschobben](https://github.com/rschobben): no more beeping on an empty
  charger with "Regulate on the protection limits alone" (#97) and the optional
  start at the highest current the protection limits allow (#108).
- [@gaetanars](https://github.com/gaetanars): reconnection after
  `release_connection` (#71), reporting a refused current write (#73), the
  surplus controller cleanup (#74) and surplus state that survives a restart
  (#76).
- [@tiiiit74](https://github.com/tiiiit74): the French setup guide for the dé
  charger (#55) and the clearer protection-limit labels (#86). Also the
  three-phase load-balancing discussion (#44) and the solar-router report (#56).
- [@panther7](https://github.com/panther7): the Tuya Local Key documentation
  (#53).
- [@vsajer](https://github.com/vsajer): the Czech translation (#51).
- [@BadgerBadgerAndFox](https://github.com/BadgerBadgerAndFox): the continuous
  mode ceiling fix (#24).
- [@1ud0v1c0](https://github.com/1ud0v1c0): continuous 1 A current regulation
  (#11).

#### Reporters and testers

Many changes started as someone else's report, DP dump or test on real hardware.
Thank you to:

- [@SergioMonC](https://github.com/SergioMonC): the maximum charging current (#21),
  the inverter-output cap (#22), the options form that dropped sensor picks (#26),
  the battery-floor and off-peak question (#31), the charge switch that reverted
  (#36), and long testing of the protection limits.
- [@nilsburg](https://github.com/nilsburg): the empty off-peak window (#30), the
  off-peak sensor (#32) and off-peak settings being ignored (#43).
- [@acca84](https://github.com/acca84): the first setup and surplus-mode questions
  (#1, #2, #3) and the Tuya Local Key add-on tip (#25).
- [@merlino1975](https://github.com/merlino1975): session energy, history and
  multi-vehicle tracking (#4) and the connection-loss report (#52).
- [@alexkoel1958](https://github.com/alexkoel1958): the minimum-current question
  (#72) and testing the beta that answered it.
- [@sailorontherocks](https://github.com/sailorontherocks): the 7.4 kW wallbox
  dumps and tests (#35, #33).
- [@fcal1986](https://github.com/fcal1986): the three-phase surplus calculation
  (#41).
- [@fcofernandez](https://github.com/fcofernandez): the unsupported DP layout of
  the dé portable charger, firmware 1.1.25 (#46).
- [@panther7](https://github.com/panther7): the dé 3.5 kW models and testing the
  `qccdz_v1` profile on them (#54).
- [@Tmnhphone](https://github.com/Tmnhphone): the Depow 7.4 kW wallbox (#57).
- [@MarianBe](https://github.com/MarianBe): the false "charging slower than usual"
  alert, where DP 105 `d` is plug-in time (#59).
- [@bjoern477](https://github.com/bjoern477) (#39) and
  [@fdelaby](https://github.com/fdelaby) (#38): the start-of-session failures.
- [@grinder1337](https://github.com/grinder1337): the disconnection at midnight
  (#34).
- [@mchacher](https://github.com/mchacher) (#37) and
  [@udontgetme](https://github.com/udontgetme) (#37, #45): which dé model matches
  which profile, and the 11 kW dump.
- [@grchb-82](https://github.com/grchb-82) (#5) and
  [@dorr14](https://github.com/dorr14) (#7): the 11 kW 3-phase mobile wallbox
  request and the L1 power sensor that stayed stuck.
- [@Banana5kin](https://github.com/Banana5kin): reading the battery SOC from the
  vehicle (#29).
- [@Cerz0](https://github.com/Cerz0) (#42),
  [@rumbur2020-netizen](https://github.com/rumbur2020-netizen) (#95) and
  [@tankca-max](https://github.com/tankca-max) (#91): new models and setups, not
  all of them covered yet.
- [@ahyear](https://github.com/ahyear): the AFYEEV data points and a capture taken
  while charging (#110), which became the `afyeev_v1` profile.
- [@robimarko](https://github.com/robimarko) and
  [@acidkewpie](https://github.com/acidkewpie): help and feedback to other users
  in the issues.
- [@woutervanranst](https://github.com/woutervanranst): the first encouraging word
  (#8).

Those reports are what the supported-model list is built from.

## Licence

[MIT](LICENSE).
