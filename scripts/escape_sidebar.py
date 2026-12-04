"""Escape markdown in the sidebar item texts of a `_quarto.yml` (in place).

Used by `scripts/bin/quarto`; see there for why.

Usage: python scripts/escape_sidebar.py _quarto.yml
"""

import re
import sys
from pathlib import Path

import yaml

path = Path(sys.argv[1])
text = path.read_text()
# keep the leading comments: Great Docs recognises its build directory by them
header = re.match(r"(?:#.*\n|\n)*", text).group(0)
config = yaml.safe_load(text)
count = 0


def escape(items: list) -> None:
    global count
    for item in items:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if isinstance(text, str) and re.search(r"(?<!\\)[_*]", text):
            item["text"] = re.sub(r"(?<!\\)([_*])", r"\\\1", text)
            count += 1
        escape(item.get("contents", []))


for sidebar in config.get("website", {}).get("sidebar", []):
    escape(sidebar.get("contents", []))

if count:
    path.write_text(header + yaml.safe_dump(config, sort_keys=False, allow_unicode=True))
print(f"escape_sidebar: escaped {count} sidebar texts", file=sys.stderr)
