"""Render the compatibility tables of the README from docs/compatible-chargers.json.

The data file is the single source: edit it, then run

    python tools/compat_table.py          # rewrite README.md
    python tools/compat_table.py --check  # exit 1 when README.md is out of date

Each table sits between a pair of ``<!-- compat:NAME:start -->`` /
``<!-- compat:NAME:end -->`` markers in the README, so the prose around them stays
hand-written. Pure standard library: it must run anywhere, with nothing installed.
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "compatible-chargers.json"
README = ROOT / "README.md"

STATUS_LABELS = {
    "full": "✅ Full",
    "partial": "🟡 Partial",
    "reported": "🧪 Reported",
}


def _cell(value: str | None) -> str:
    return "—" if not value else str(value).replace("|", "\\|")


def _profiles(names: list[str]) -> str:
    return " or ".join(f"`{name}`" for name in names)


def render_supported(data: dict) -> str:
    lines = [
        "| Charger | Tuya reference | Firmware | Profile | Status | Works | Limits | Refs |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in data["supported"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    _cell(row["charger"]),
                    _cell(row["tuya_reference"]),
                    _cell(row.get("firmware")),
                    _profiles(row["profiles"]),
                    STATUS_LABELS[row["status"]],
                    _cell(row["works"]),
                    _cell(row.get("limits")),
                    ", ".join(row.get("refs", [])),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def render_not_supported(data: dict) -> str:
    lines = [
        "| Charger | Tuya reference | What is known | What is needed | Refs |",
        "|---|---|---|---|---|",
    ]
    for row in data["not_supported"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    _cell(row["charger"]),
                    _cell(row["tuya_reference"]),
                    _cell(row["known"]),
                    _cell(row["needed"]),
                    ", ".join(row.get("refs", [])),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def render_matrix(data: dict) -> str:
    matrix = data["matrix"]
    columns = matrix["columns"]
    lines = [
        "| | " + " | ".join(column["label"] for column in columns) + " |",
        "|---|" + "---|" * len(columns),
    ]
    for row in matrix["rows"]:
        lines.append("| " + " | ".join([row["feature"], *row["cells"]]) + " |")
    return "\n".join(lines)


RENDERERS = {
    "supported": render_supported,
    "not-supported": render_not_supported,
    "matrix": render_matrix,
}


def _block(name: str) -> re.Pattern[str]:
    return re.compile(
        rf"(<!-- compat:{re.escape(name)}:start -->\n).*?(\n<!-- compat:{re.escape(name)}:end -->)",
        re.DOTALL,
    )


def render_readme(readme: str, data: dict) -> str:
    for name, renderer in RENDERERS.items():
        pattern = _block(name)
        if not pattern.search(readme):
            raise SystemExit(f"README.md has no compat:{name} markers")
        body = renderer(data)
        readme = pattern.sub(lambda m, body=body: m.group(1) + body + m.group(2), readme)
    return readme


def main(argv: list[str]) -> int:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    current = README.read_text(encoding="utf-8")
    updated = render_readme(current, data)
    if "--check" in argv:
        if updated != current:
            print("README.md is out of date: run `python tools/compat_table.py`.")
            return 1
        return 0
    if updated != current:
        README.write_text(updated, encoding="utf-8")
        print("README.md updated.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
