"""Find every reference entry that makes the Great Docs API reference step fail.

`great-docs build` stops at the first entry that raises, and in dynamic mode it then
retries the whole reference statically. This runs the same step directly, but
records each failing entry and carries on, so one run lists them all.

Run `great-docs build` first (so `docs/_quarto/default/_quarto.yml` exists).

Usage: python scripts/probe_apiref.py [--static]
"""

import os
import sys
import traceback
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "docs" / "_quarto" / "default"

sys.path.insert(0, str(ROOT / "src"))

import great_docs._apiref.resolve as resolve  # noqa: E402
from great_docs._apiref.api_reference import APIReference  # noqa: E402

failures: list[tuple[str, BaseException]] = []
original = resolve.Resolver._resolve_entry


def _resolve_entry(self, entry):  # noqa: ANN001, ANN202
    try:
        return original(self, entry)
    except Exception as e:  # noqa: BLE001
        failures.append((getattr(entry, "name", repr(entry)), e))
        return None


resolve.Resolver._resolve_entry = _resolve_entry


def main() -> None:
    quarto_yml = BUILD / "_quarto.yml"
    config = yaml.safe_load(quarto_yml.read_text())
    config["api-reference"]["dynamic"] = "--static" not in sys.argv
    probe_yml = BUILD / "_probe.yml"
    probe_yml.write_text(yaml.safe_dump(config, sort_keys=False))

    os.chdir(BUILD)
    with open(os.devnull, "w") as devnull:
        stderr, sys.stderr = sys.stderr, devnull  # silence griffe's docstring warnings
        try:
            APIReference(str(probe_yml)).build()
        finally:
            sys.stderr = stderr
            probe_yml.unlink()

    print(f"{len(failures)} failing entries")
    for name, e in failures:
        frame = traceback.extract_tb(e.__traceback__)[-1]
        where = f"{Path(frame.filename).name}:{frame.lineno} in {frame.name}"
        print(f"- {name}: {type(e).__name__}: {str(e).splitlines()[0][:160]} [{where}]")


if __name__ == "__main__":
    main()
