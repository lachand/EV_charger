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

Both are marked in the output ("refresh sent"). They change nothing on the charger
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


def send_updatedps(device: Any) -> bool:
    """Ask the module to refresh its cached DPs. True when the request was sent."""
    try:
        device.updatedps(list(REFRESH_DPS))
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
        "--write-188",
        action="store_true",
        help="once, after the first read, write DP 188 = true, the Refresh button (experiment)",
    )
    args = parser.parse_args()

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
    deadline = time.monotonic() + args.duration
    try:
        while time.monotonic() < deadline:
            now = time.strftime("%H:%M:%S")
            if args.updatedps and send_updatedps(device):
                print(f"{now}  refresh sent (updatedps {list(REFRESH_DPS)})")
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
                    print(f"{now}  changed: {moved}" if moved else f"{now}  no change")
                previous = dps
                if args.write_188 and not wrote_188 and write_refresh_dp(device):
                    wrote_188 = True
                    print(f"{now}  refresh sent (DP {REFRESH_WRITE_DP} = true)")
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
    return 0 if reads else 1


if __name__ == "__main__":
    raise SystemExit(main())
