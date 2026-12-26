import copy
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, NamedTuple

import orjson
from line_protocol_parser import parse_line

from src.fhir_serde.dot_parser import Node
from src.fhir_serde.model import FhirYamlConfig, FieldDef, MappingDef

# A mapping can derive codes from a value that differs in every reading.
MAX_TEMPLATES = 1000


def tokenize_path(path: str) -> list[tuple[str, str | int]]:

    tokens: list[tuple[str, str | int]] = []
    i = 0
    n = len(path)
    buf: list[str] = []

    def flush_field():
        nonlocal buf
        if buf:
            tokens.append(("field", "".join(buf)))
            buf = []

    while i < n:
        c = path[i]

        if c == ".":
            flush_field()
            i += 1
            continue

        if c == "[":
            flush_field()
            i += 1  # move past '['
            if i >= n:
                raise ValueError(f"Unclosed '[' in path: {path!r}")

            # read digits
            start = i
            while i < n and path[i].isdigit():
                i += 1

            if start == i:
                raise ValueError(f"Empty or non-numeric index in brackets in path: {path!r}")

            if i >= n or path[i] != "]":
                raise ValueError(f"Unclosed or malformed index in path: {path!r}")

            idx_str = path[start:i]
            tokens.append(("index", int(idx_str)))
            i += 1  # move past ']'
            continue

        if c == "]":
            # stray closing bracket
            raise ValueError(f"Stray ']' in path: {path!r}")

        # normal field character
        buf.append(c)
        i += 1

    flush_field()
    return tokens


@lru_cache(maxsize=4096)
def _path_tokens(path: str) -> tuple[tuple[str, str | int], ...]:
    return tuple(tokenize_path(path))


def _overlap(path: str, other: str) -> bool:
    """Whether the paths are equal or one contains the other."""
    return all(a == b for a, b in zip(_path_tokens(path), _path_tokens(other), strict=False))


def _raw_keys(field_def: FieldDef) -> tuple[str, ...]:
    """The keys of the input data that can hold the field's value, in the order to try them."""
    line_protocol = field_def.lineProtocol
    if line_protocol:
        if line_protocol.type == "measurement":
            return ("__measurement__",)
        if line_protocol.type == "timestamp":
            return ("__timestamp__",)
        if line_protocol.name:
            return (line_protocol.name, field_def.name)
    return (field_def.name,)


class _OwnField(NamedTuple):
    """A field whose value is set in a copy of a template, with everything that is the same for each reading."""

    definition: FieldDef
    raw_keys: tuple[str, ...]
    parents: tuple[str | int, ...]
    leaf: str | int

    @classmethod
    def of(cls, field_def: FieldDef) -> "_OwnField":
        *parents, leaf = (token for _, token in _path_tokens(field_def.target))
        return cls(field_def, _raw_keys(field_def), tuple(parents), leaf)

    def raw_value(self, all_raw: dict[str, Any]) -> Any:
        for key in self.raw_keys:
            if key in all_raw:
                return all_raw[key]
        return None

    def set(self, resource: dict, value: Any) -> None:
        target = resource
        for token in self.parents:
            target = target[token]
        target[self.leaf] = value


def _index_mappings(mappings: list[MappingDef] | None) -> dict[str, dict[str, str]]:
    """Index the mappings table by field name and key. The first entry for a key wins."""
    index: dict[str, dict[str, str]] = {}
    for mapping in mappings or []:
        entries = index.setdefault(mapping.fieldName, {})
        for entry in mapping.map:
            entries.setdefault(entry.key, entry.value)
    return index


def _normalize_timestamp(value: str) -> str:
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    # Legacy naive input retains its historical UTC interpretation.
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    return instant.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _apply_transforms(
    value: Any,
    field_def: FieldDef,
    mappings: dict[str, dict[str, str]],
) -> Any:
    """Apply the transform chain defined on a FieldDef."""
    if not field_def.transform:
        return value

    result = value
    for t in field_def.transform:
        if t.type == "toLowerCase" and isinstance(result, str):
            result = result.lower()
        elif t.type == "replace" and isinstance(result, str) and t.params and len(t.params) >= 2:
            result = result.replace(t.params[0], t.params[1])
        elif t.type == "normalizeTimestamp" and isinstance(result, str):
            result = _normalize_timestamp(result)
        elif t.type == "append" and isinstance(result, str) and t.params:
            # Database-supplied mappings may still use the old suffix rule.
            if t.params == ["Z"] and field_def.target in {
                "effectiveDateTime", "effectivePeriod.start", "effectivePeriod.end",
            }:
                result = _normalize_timestamp(result)
            else:
                result = result + t.params[0]
        elif t.type == "prepend" and isinstance(result, str) and t.params:
            result = t.params[0] + result
        elif t.type == "map":
            mapped = mappings.get(field_def.name, {}).get(str(result))
            if mapped is not None:
                result = mapped
    return result


def _read_fhir_path(fhir_dict: dict, path: str) -> Any:
    """Read a value from a nested dict using a dot/bracket path."""
    tokens = _path_tokens(path)
    current: Any = fhir_dict
    for tok_type, tok_val in tokens:
        if current is None:
            return None
        if tok_type == "field":
            if isinstance(current, dict):
                current = current.get(tok_val)
            else:
                return None
        elif tok_type == "index":
            if isinstance(current, list) and tok_val < len(current):
                current = current[tok_val]
            else:
                return None
    return current


class FhirParser:
    def __init__(self, yaml_basis: FhirYamlConfig, category_name: str, nodes: list[Node] | None = None):
        copy_yaml = yaml_basis.model_copy(deep=True)

        yaml_basis.measurement.paths = [
            p for p in copy_yaml.measurement.paths
            if p.path == category_name
        ]

        if len(yaml_basis.measurement.paths) != 1:
            raise RuntimeError(f"there should be exactly one applicable category, but there are {yaml_basis.measurement.paths}")

        self._measurement_path = yaml_basis.measurement.paths[0]
        measurement_fields = self._measurement_path.fields
        metadata_fields = yaml_basis.metadata.fields
        self._mappings = _index_mappings(self._measurement_path.mappings)

        self.all_fields: list[FieldDef] = measurement_fields + metadata_fields
        self.nodes = nodes or []
        self.fhir_dict: dict = {}

        raw_fields = [f for f in self.all_fields if f.value is None and f.fhirSource is None]
        own_fields = [f for f in raw_fields if self._is_independent(f, raw_fields)]
        self._own_fields = [_OwnField.of(f) for f in own_fields]
        self._shared_fields = [f for f in raw_fields if f not in own_fields]
        self._templates: dict[tuple, bytes] = {}

    def _is_independent(self, field_def: FieldDef, raw_fields: list[FieldDef]) -> bool:
        """Whether nothing else in the resource depends on the field's value."""
        others = [f.fhirSource or f.target for f in self.all_fields if f not in raw_fields]
        others += [f.target for f in self.all_fields if f.fhirSource is not None]
        # Fields with the same target replace each other in order.
        others += [f.target for f in raw_fields if f.target != field_def.target]
        return not any(_overlap(field_def.target, other) for other in others)

    def build_fhir(self, lp_record: str) -> dict:
        lp_dict = parse_line(lp_record)

        fields: dict[str, str | int | float] = lp_dict["fields"]
        tags: dict[str, str] = lp_dict["tags"]
        measurement: str = lp_dict["measurement"]
        time: int = lp_dict["time"]

        self.fhir_dict = {}

        # 1) Set constant-value fields
        for field_def in self.all_fields:
            if field_def.value is not None:
                self.build_path(field_def.target, field_def.value)

        # 2) Set fields from raw source (line protocol fields + tags)
        all_raw = {**tags, **fields}
        for field_def in self.all_fields:
            if field_def.rawSource is not None or field_def.lineProtocol is not None:
                raw_value = self._resolve_raw_value(field_def, all_raw)
                if raw_value is not None:
                    transformed = _apply_transforms(raw_value, field_def, self._mappings)
                    self.build_path(field_def.target, transformed)

        # 3) Set fields derived from other FHIR fields (fhirSource)
        self._resolve_derived_fields()

        return self.fhir_dict

    def build_fhir_from_telemetry(
        self,
        *,
        fields: dict[str, Any],
        tags: dict[str, str],
        measurement: str,
        timestamp: str,
    ) -> dict:
        """Build a FHIR resource from a db_lord telemetry record (already parsed JSON).

        Readings that differ only in independent values share a template, so the rest is built once.
        """
        all_raw: dict[str, Any] = {**tags, **fields}
        # Also inject measurement name and timestamp for fields that reference them
        all_raw["__measurement__"] = measurement
        all_raw["__timestamp__"] = timestamp

        own = [(field, field.raw_value(all_raw)) for field in self._own_fields]
        shared = tuple(self._resolve_raw_value(f, all_raw) for f in self._shared_fields)
        if not all(value is None or isinstance(value, str) for value in shared):
            return self._build_from_raw(all_raw)  # 1, 1.0 and True would be the same key

        key = (shared, tuple(value is None for _, value in own))
        template = self._templates.get(key)
        if template is None:
            if len(self._templates) >= MAX_TEMPLATES:
                self._templates.clear()
            resource = self._build_from_raw(all_raw)
            for field, value in own:
                if value is not None:
                    field.set(resource, None)
            template = self._templates[key] = orjson.dumps(resource)

        result = orjson.loads(template)  # much faster than copying the resource
        for field, value in own:
            if value is not None:
                field.set(result, _apply_transforms(value, field.definition, self._mappings))
        return result

    def _build_from_raw(self, all_raw: dict[str, Any]) -> dict:
        self.fhir_dict = {}

        # 1) Set constant-value fields
        for field_def in self.all_fields:
            if field_def.value is not None:
                self.build_path(field_def.target, field_def.value)

        # 2) Set fields from raw data (fields + tags)
        for field_def in self.all_fields:
            if field_def.value is not None:
                continue  # already handled
            if field_def.fhirSource is not None:
                continue  # handled in pass 3

            raw_value = self._resolve_raw_value(field_def, all_raw)
            if raw_value is not None:
                transformed = _apply_transforms(raw_value, field_def, self._mappings)
                self.build_path(field_def.target, transformed)

        # 3) Set fields derived from other FHIR fields (fhirSource)
        self._resolve_derived_fields()

        return self.fhir_dict

    def _resolve_derived_fields(self) -> None:
        """Set fhirSource fields. A field can derive from another derived field that comes later
        in the mapping (e.g. valueUnit from code.coding[0].code), so repeat until nothing changes."""
        pending = [f for f in self.all_fields if f.fhirSource is not None]
        while pending:
            remaining = []
            for field_def in pending:
                source_val = _read_fhir_path(self.fhir_dict, field_def.fhirSource)
                if source_val is None:
                    remaining.append(field_def)
                    continue
                transformed = _apply_transforms(source_val, field_def, self._mappings)
                self.build_path(field_def.target, transformed)
            if len(remaining) == len(pending):
                return
            pending = remaining

    @staticmethod
    def _resolve_raw_value(field_def: FieldDef, all_raw: dict[str, Any]) -> Any:
        """Resolve the raw value for a field from the input data."""
        return next((all_raw[key] for key in _raw_keys(field_def) if key in all_raw), None)

    def find_node_by_field_name(self, field_name: str) -> Node | None:

        for node in self.nodes:
            if node.name == field_name:
                return node

        return None

    def deduct_partial_fhir(self, node: Node | None, field_value: str | int | float):

        if node is None:
            return

        target_path = self.find_path_by_field_name(node.name)
        if target_path is None:
            raise RuntimeError("no target_path set for field")

        self.build_path(target_path, field_value)


    def find_path_by_field_name(self, field_name: str) -> str | None:

        for f in self.all_fields:
            if f.name == field_name:

                return f.target

        return None


    def build_path(self, path: str, field_value: str | int | float):

        tokens = _path_tokens(path)
        if not tokens:
            raise ValueError(f"No tokens were generated for path {path!r}")

        current: Any = self.fhir_dict
        parent: Any = None
        parent_key: Any = None

        for i, (tok_type, tok_val) in enumerate(tokens):
            last = (i == len(tokens) - 1)
            next_type = tokens[i + 1][0] if not last else None

            if tok_type == "field":
                field_name = tok_val

                if not isinstance(current, dict):
                    new_obj: dict = {}
                    if parent is None:
                        raise TypeError(f"Root must be a dict to set field {field_name!r} in path {path!r}")
                    if isinstance(parent, dict):
                        parent[parent_key] = new_obj
                    else:
                        parent[parent_key] = new_obj
                    current = new_obj

                if last:
                    current[field_name] = copy.deepcopy(field_value)
                else:
                    if field_name not in current or current[field_name] is None:
                        current[field_name] = [] if next_type == "index" else {}
                    parent, parent_key = current, field_name
                    current = current[field_name]

            elif tok_type == "index":
                index = tok_val

                if not isinstance(current, list):
                    new_arr: list = []
                    if parent is None:
                        raise TypeError(f"Root must be a list to set index {index} in path {path!r}")
                    if isinstance(parent, dict):
                        parent[parent_key] = new_arr
                    else:  # parent is a list
                        parent[parent_key] = new_arr
                    current = new_arr


                while len(current) <= index:
                    current.append(None)

                if last:
                    current[index] = copy.deepcopy(field_value)
                else:
                    if current[index] is None:
                        current[index] = [] if next_type == "index" else {}
                    parent, parent_key = current, index
                    current = current[index]

            else:
                raise ValueError(f"Unknown token type: {tok_type!r}")
