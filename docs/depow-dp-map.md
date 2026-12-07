# depow charger data points (`depow_v2`)

What is known about each data point (DP), where it comes from, and how sure it is. The
numbers were reverse engineered from real dumps (issues #5, #34, #35, #52, #57, #115,
#118), cross-checked against make-all/tuya-local (`dewall_evcharger.yaml`), and, for the
state and protection codes, DEPOW's own Home Assistant file (`my_ev_charger.yaml`, product id
`uapob5ipmqhve8yw`, shared in discussion #113). That file documents only DP 101, 102, 105,
106, 140, 141, 142, 150, 151, 156 (155 is commented out); every other DP below comes from
our dumps or tuya-local.

Confidence: **vendor** = stated by DEPOW; **confirmed** = checked on hardware;
**strong** = consistent across several dumps; **weak** = a guess, not to build on.

| DP | Role | Notes | Confidence |
|---|---|---|---|
| 101 | Operating state, numeric, **also carries the protection codes** | 101 sleep, 200 plugged in, 201 charge finished, 202 charge scheduled, 204 paused, 300 charging; 4xx/5xx are protections (below), per DEPOW's file. Writing 300 starts a charge and 200 is the stop on chargers with no DP 140 (the stop is unconfirmed) | vendor (codes), confirmed (start) |
| 102 | Live measurements (JSON) (DEPOW's file also mentions RSSI, not seen in any dump) | `L1/L2/L3` = `[voltage 0.1 V, current 0.1 A, quantised power]`, `t` temperature 0.1 °C, `d` session duration 0.1 s, `e` session energy 0.1 kWh. Keeps its last value after a session ends | confirmed |
| 103 | Self-test result | Only in a read after the charger reported it | strong |
| 104 | Alarm (JSON) | `{"t": "date time", "v": code}`, the same codes as below. Only in a read while the charger reports it. Not in DEPOW's file: when it is absent, a protection code on DP 101 becomes the alarm | vendor (codes) |
| 105 | Last completed session | `{t, s, e, d seconds, c 0.1 kWh}` | confirmed |
| 106 | Charger info (JSON), which DEPOW's file says can also be written | `fv` firmware, `r` residual-current type, `cp` Control Pilot voltage in volts (12 V idle, about 6 V charging), `e` and `t` lifetime counters (see below) | `fv`, `r`, `cp`: strong |
| 107 | Selectable currents | list, e.g. `[6, 8, 10, 13, 16]` | confirmed |
| 109 | State string | SLEEP, IDLE, IDLEINS, WORKING, WAIT, PAUSE, STOP, ERRORPAUSE. Not in every read: the integration then uses DP 101 | strong |
| 140 | Start / stop | Not on every model. DEPOW's file names it "pause charging" | confirmed |
| 141, 142 | Reset, reboot | tuya-local and this integration use 142 as the restart (pressing it on a 1.9.7 rebooted the charger and left the pairing intact). DEPOW's file labels 141 "device restart" and 142 "restore factory settings", so the labels do not match: do not rely on 141 or 142 beyond the restart button | unclear |
| 150, 152 | Current setpoint, maximum current | | confirmed |
| 151 | Schedule | `{m, dt, ss, se}` (`m` 2 = on) | confirmed |
| 153 | Language | per tuya-local | weak |
| 154 | Plug-in action | 0 prompt (wait for authorisation, the app's "Plug Charge" off), 1 charge, 2 idle | strong |
| 155, 156 | NFC, unearthed mode | 156 confirmed by DEPOW's file ("ground-free mode"); 155 is in their file but commented out; both present as `false` on several dumps | 156 vendor, 155 strong |
| 157 | Product variant | 1 = no NFC | strong |
| 188 | Refresh | per tuya-local; `false` on every dump | weak |
| 189 | Unknown | Varies (337 then 444 during one charge, 475, 516, 561); not read | unknown |
| 190 | Unknown | Seen once, on a 1.9.22 firmware | unknown |

## Protection codes (DP 101, and DP 104 when present)

| Code | Reason | Key |
|---|---|---|
| 400 | Overcurrent protection (about 1.25 x the setpoint, per DEPOW) | `overcurrent_protection` |
| 401 | Overvoltage | `overvoltage_protection` |
| 402 | Undervoltage | `undervoltage_protection` |
| 403 | Over-temperature | `over_temperature_protection` |
| 500 | Self-test failed | `self_test_failed` |
| 501 | Leakage current | `leakage_current_protection` |
| 502 | Relay fault | `relay_fault` |
| 503 | Leakage self-test failed | `leakage_self_test_failed` |
| 504 | Control Pilot fault | `control_pilot_fault` |
| 507 | Earth fault | `earth_fault` |

The table is DEPOW's, given for one charger. Other firmwares may differ, so a code that is
not listed is shown as it comes, never guessed. The alarm sensor exposes `code` and
`reason`, and keeps the last alarm (`last_alarm`, `last_code`, `last_reason`,
`last_alarm_seen_at`) after the charger stops reporting it.

## Lifetime counters in DP 106 (not used yet)

`e` looks like the charger's lifetime energy in 0.01 kWh (12408 on one charger, whose
logged sessions add up to 124.9 kWh), and `t` is a lifetime counter whose unit is unknown.
The integration reads neither until they are confirmed.
