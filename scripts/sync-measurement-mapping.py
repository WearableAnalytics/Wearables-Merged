#!/usr/bin/env python3
"""Copy the canonical numeric mapping, or check that its consumers match it."""

import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    canonical = root / "services/backend/fhir-mapper-validator/config/mapping.yaml"
    content = canonical.read_text(encoding="utf-8")
    outputs = {
        "services/backend/extraction-service/src/app/default_fhir_mapping.yaml": content,
    }
    stale = []
    for name, expected in outputs.items():
        path = root / name
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current != expected:
            stale.append(name)
            if not args.check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(expected, encoding="utf-8")
    if args.check and stale:
        parser.exit(1, "Run scripts/sync-measurement-mapping.py to update:\n" + "\n".join(stale) + "\n")


if __name__ == "__main__":
    main()
