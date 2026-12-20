#!/usr/bin/env python3
"""Record a charger's data points over time, to see what changes and when.

Run it ON A MACHINE ON THE SAME NETWORK as the charger, with the integration
stopped (the charger accepts one local connection at a time, so Home Assistant,
the Tuya app and this script cannot hold it together).

It does a plain ``status()`` read every ``--interval`` seconds, prints the DPs
that changed since the previous read, and ends with a summary of how often each
DP changed. That answers two questions that dumps taken once cannot:

- which DP moves when you start/stop a charge, change the current, unplug (do
  those actions while it runs, and note the time);
- whether the charger refreshes its values at all (a DP that never changes while
  a charge is running is frozen at the module: #35, #118).

Usage:
    python3 tools/capture_dps.py --device-id bfXXXXXXXXXXXXXXXXXXXX \\
        --host 192.168.1.50 --local-key YOUR_KEY --version 3.5 \\
        --duration 600 --out capture.jsonl

Two optional experiments, for a charger whose values look frozen while it is idle (#35,
#118). Run them with no car charging, and compare with a run without them:

    --updatedps   before every read, ask the module to refresh DP 102, 106 and 109
                  (tinytuya's ``updatedps``). If DP 102 then changes where it did not
                  before, the module can be made to refresh on demand.
    --write-188   once, after the first read, write DP 188 = true, which tuya-local
                  documents as a "Refresh" button. Only some firmwares report DP 188.

For a charger that is not a depow (#139: an Andalung whose app shows a voltage and a power
that no read contains), name the data points to ask for instead of 102, 106 and 109. It
takes numbers and ranges, and it implies ``--updatedps``:

    --refresh-dps 1-30,100-130   ask the module to refresh each of these DPs before every read

The module only answers for the DPs it has, so asking for too many is harmless; a DP that
appears in the output after this and was not there before is one worth reporting.

A write may also wake the charger's controller, which then reports its values once
(#118). Two more experiments repeat a harmless write, to see whether the refresh happens
every time and not by chance. Both end with "N refreshes sent, M followed by a change":

    --write-188-every SECONDS         write DP 188 = true every SECONDS (try 120)
    --write-150-same-every SECONDS    write the current setpoint (DP 150) back with its own
                                      value every SECONDS: it changes nothing, but it is a
                                      real write, so use it with no car charging

Each is marked in the output ("refresh sent"). They change nothing on the charger
beyond asking for fresh values; nothing else is written.

The local key is never printed or written. ``capture.jsonl`` holds one JSON
object per read (time and DPs) and is safe to attach to an issue, although it
does contain the device id if a DP carries it (check before posting).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from typing import Any


def _read(device: Any) -> dict[str, Any] | None:
    payload = device.status()
    if not isinstance(payload, dict) or "Error" in payload:
        print(f"  read failed: {payload.get('Error') if isinstance(payload, dict) else payload}")
        return None
    dps = payload.get("dps")
    return dps if isinstance(dps, dict) else None


REFRESH_DPS = (102, 106, 109)
REFRESH_WRITE_DP = "188"
SETPOINT_DP = "150"


def parse_dp_list(text: str) -> tuple[int, ...]:
    """DP numbers from "102,106" or "1-30,100-110" (inclusive ranges), sorted, no repeats."""
    numbers: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            low, _, high = part.partition("-")
            first = int(low)
            last = int(high) if high else first
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a DP number or range: {part!r}") from None
        if first < 1 or last < first or last > 255:
            raise argparse.ArgumentTypeError(f"DP numbers go from 1 to 255, got {part!r}")
        numbers.update(range(first, last + 1))
    if not numbers:
        raise argparse.ArgumentTypeError("no DP number given")
    return tuple(sorted(numbers))


def send_updatedps(device: Any, dps: tuple[int, ...] = REFRESH_DPS) -> bool:
    """Ask the module to refresh its cached DPs. True when the request was sent."""
    try:
        device.updatedps(list(dps))
    except Exception as err:  # an experiment: report, never abort the capture
        print(f"  updatedps failed: {err}")
        return False
    return True


def write_refresh_dp(device: Any) -> bool:
    """Write DP 188 = true (the "Refresh" button of tuya-local). True when sent."""
    try:
        payload = device.set_value(REFRESH_WRITE_DP, True)
    except Exception as err:  # an experiment: report, never abort the capture
        print(f"  DP {REFRESH_WRITE_DP} write failed: {err}")
        return False
    if isinstance(payload, dict) and "Error" in payload:
        print(f"  DP {REFRESH_WRITE_DP} write failed: {payload['Error']}")
        return False
    return True


def write_setpoint_back(device: Any, dps: dict[str, Any]) -> bool:
    """Write the current setpoint (DP 150) back with its own value. True when sent.

    A real write that changes nothing: it tells whether any write makes the module report
    its values, without touching the charger's behaviour.
    """
    value = dps.get(SETPOINT_DP)
    if not isinstance(value, int) or isinstance(value, bool):
        print(f"  DP {SETPOINT_DP} is not in the read: nothing to write back")
        return False
    try:
        payload = device.set_value(SETPOINT_DP, value)
    except Exception as err:  # an experiment: report, never abort the capture
        print(f"  DP {SETPOINT_DP} write failed: {err}")
        return False
    if isinstance(payload, dict) and "Error" in payload:
        print(f"  DP {SETPOINT_DP} write failed: {payload['Error']}")
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--local-key", required=True)
    parser.add_argument("--version", default="3.5")
    parser.add_argument("--interval", type=float, default=15.0, help="seconds between reads")
    parser.add_argument("--duration", type=float, default=600.0, help="total seconds to record")
    parser.add_argument("--out", help="write one JSON line per read to this file")
    parser.add_argument(
        "--updatedps",
        action="store_true",
        help="before every read, ask the module to refresh DP 102, 106 and 109 (experiment)",
    )
    parser.add_argument(
        "--refresh-dps",
        type=parse_dp_list,
        metavar="LIST",
        help="like --updatedps, for these DPs instead, e.g. 1-30,100-130 (experiment)",
    )
    parser.add_argument(
        "--write-188",
        action="store_true",
        help="once, after the first read, write DP 188 = true, the Refresh button (experiment)",
    )
    parser.add_argument(
        "--write-188-every",
        type=float,
        metavar="SECONDS",
        help="write DP 188 = true every SECONDS (experiment)",
    )
    parser.add_argument(
        "--write-150-same-every",
        type=float,
        metavar="SECONDS",
        help="write the current setpoint back with its own value every SECONDS (experiment)",
    )
    args = parser.parse_args()
    refresh_dps = args.refresh_dps or REFRESH_DPS
    refresh_before_reads = args.updatedps or args.refresh_dps is not None

    try:
        import tinytuya
    except ImportError:
        print("tinytuya is not installed: pip install tinytuya", file=sys.stderr)
        return 2

    device = tinytuya.Device(
        dev_id=args.device_id,
        address=args.host,
        local_key=args.local_key,
        version=float(args.version),
    )
    device.set_socketTimeout(5)
    device.set_socketRetryLimit(1)

    out = open(args.out, "w", encoding="utf-8") if args.out else None  # noqa: SIM115
    changes: Counter[str] = Counter()
    seen: set[str] = set()
    previous: dict[str, Any] | None = None
    reads = 0
    wrote_188 = False
    next_188 = next_150 = 0.0  # monotonic time of the next repeated write
    refreshes = followed = 0
    awaiting_change = False  # a refresh was sent and no read has moved since
    deadline = time.monotonic() + args.duration
    try:
        while time.monotonic() < deadline:
            now = time.strftime("%H:%M:%S")
            if refresh_before_reads and send_updatedps(device, refresh_dps):
                print(f"{now}  refresh sent (updatedps {list(refresh_dps)})")
            dps = _read(device)
            if dps is not None:
                reads += 1
                seen.update(dps)
                if out is not None:
                    out.write(json.dumps({"time": now, "dps": dps}) + "\n")
                    out.flush()
                if previous is None:
                    print(f"{now}  first read: {json.dumps(dps, sort_keys=True)}")
                else:
                    moved = {
                        k: (previous.get(k), v) for k, v in dps.items() if previous.get(k) != v
                    }
                    for key in moved:
                        changes[key] += 1
                    if awaiting_change and any(key in map(str, refresh_dps) for key in moved):
                        followed += 1
                        awaiting_change = False
                    print(f"{now}  changed: {moved}" if moved else f"{now}  no change")
                previous = dps
                if args.write_188 and not wrote_188 and write_refresh_dp(device):
                    wrote_188 = True
                    print(f"{now}  refresh sent (DP {REFRESH_WRITE_DP} = true)")
                clock = time.monotonic()
                if args.write_188_every and clock >= next_188:
                    next_188 = clock + args.write_188_every
                    if write_refresh_dp(device):
                        refreshes += 1
                        awaiting_change = True
                        print(f"{now}  refresh sent (DP {REFRESH_WRITE_DP} = true)")
                if args.write_150_same_every and clock >= next_150:
                    next_150 = clock + args.write_150_same_every
                    if write_setpoint_back(device, dps):
                        refreshes += 1
                        awaiting_change = True
                        print(f"{now}  refresh sent (DP {SETPOINT_DP} written back)")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("stopped")
    finally:
        if out is not None:
            out.close()
        device.close()

    print(f"\n{reads} successful reads. Times each DP changed:")
    for key in sorted(seen, key=lambda k: (len(k), k)):
        print(f"  DP {key}: {changes[key]}")
    if refreshes:
        print(f"{refreshes} refreshes sent, {followed} followed by a change in a refreshed DP.")
    return 0 if reads else 1


if __name__ == "__main__":
    raise SystemExit(main())
