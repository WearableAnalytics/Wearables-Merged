#!/usr/bin/env python3
"""Generate Zensical Markdown reference docs from config/mapping.yaml"""

from __future__ import annotations

from pathlib import Path
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
MAPPING_PATH = REPO_ROOT / "services" / "backend" / "fhir-mapper-validator" / "config" / "mapping.yaml"
OUTPUT_PATH = REPO_ROOT / "docs" / "services" / "fhir-mapper-validator" / "mappings.md"
GITHUB_BLOB = "https://github.com/WearableAnalytics/Wearables-Merged/blob/main/services/backend/fhir-mapper-validator/config/mapping.yaml"
GITHUB_EDIT = "https://github.com/WearableAnalytics/Wearables-Merged/edit/main/services/backend/fhir-mapper-validator/config/mapping.yaml"


def _rule_map(mappings: list[dict], field_name: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for cfg in mappings or []:
        if cfg.get("fieldName") != field_name:
            continue
        for entry in cfg.get("map") or []:
            key = entry.get("key")
            if key is not None:
                out[str(key)] = "" if entry.get("value") is None else str(entry.get("value"))
    return out


def _escape_md(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def _format_system(system: str) -> str:
    if system == "http://loinc.org/":
        return "LOINC"
    if system == "https://wearableanalytics.github.io/fhir/CodeSystem/measurement":
        return "Custom"
    return _escape_md(system)


def build_markdown(data: dict) -> str:
    contract = data.get("numericContract", "")
    paths = (data.get("measurement") or {}).get("paths") or []

    lines: list[str] = [
        "# Active FHIR Mappings",
        "",
        "This page is **automatically generated** from the FHIR mapping:",
        "",
        f"- **Repository file:** [services/backend/fhir-mapper-validator/config/mapping.yaml]({GITHUB_BLOB})",
        f"- **Edit on GitHub:** [Open in GitHub editor]({GITHUB_EDIT})",
        f"- **Numeric Contract:** {contract}",
        "- **Code systems:** LOINC (`http://loinc.org/`), Custom (`https://wearableanalytics.github.io/fhir/CodeSystem/measurement`)",
        "",
    ]

    total = 0
    sections: list[str] = []
    for path_cfg in paths:
        path = str(path_cfg.get("path", ""))
        category = path.removeprefix("measurements.").capitalize()
        mappings = path_cfg.get("mappings") or []

        key_to_code = _rule_map(mappings, "codeCodingCodeZero")
        code_to_system = _rule_map(mappings, "codeCodingSystemZero")
        code_to_display = _rule_map(mappings, "codeCodingDisplayZero")
        code_to_unit = _rule_map(mappings, "valueUnit")

        total += len(key_to_code)
        sections.append(f"## {category} ({len(key_to_code)} metrics)")
        sections.append("")
        sections.append("| Raw Type | Key | Code | Unit | Display | System |")
        sections.append("|---|---|---|---|---|---|")

        for key, code in key_to_code.items():
            raw_type = key.upper().replace("-", "_")
            unit = code_to_unit.get(code, "")
            display = code_to_display.get(code, "")
            system = code_to_system.get(code, "")
            sections.append(
                f"| `{_escape_md(raw_type)}` | {_escape_md(key)} | {_escape_md(code)} | {_escape_md(unit)} | {_escape_md(display)} | {_format_system(system)} |"
            )
        sections.append("")

    lines.append(f"Total active measurement mappings: **{total}**")
    lines.append("")
    lines.extend(sections)
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    data = yaml.safe_load(MAPPING_PATH.read_text(encoding="utf-8"))
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(build_markdown(data), encoding="utf-8")
    print(f"Generated {OUTPUT_PATH.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()
