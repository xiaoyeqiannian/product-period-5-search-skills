#!/usr/bin/env python3
"""Resolve a runtime `output_contract` into a list of required field names.

The challenge never ships `case.json`; the Skill must parse the contract at run
time and never hardcode field names. This module implements the unified rule
frozen in research/io-contract-2dd1f64c.md 3.1, extended to cover one real
boundary shape found in the local corpus:

    {"type":"object","properties":{...}}          (no `required` key)

Rule (first match wins):
  1. list[str]                       -> elements are field names            (array)
  2. dict with `required`/`fields`   -> those strings + `properties` keys    (schema)
  3. dict whose values are strings   -> keys are field names                (path-map)
  4. anything else                   -> [] with a warning                   (unknown)

JSON-Schema keywords are always excluded from the field set.

stdlib only; no network.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

# JSON-Schema structural keywords only. These are the keys that actually appear
# at the top level of schema-shaped contracts with non-field semantics. Deliberately
# NOT excluded (they are plausible field names in a path-map): notes, description,
# title, default, examples, format, minimum, result_path, ...
SCHEMA_KEYWORDS = {
    "$schema", "type", "properties", "required", "fields", "additionalProperties",
    "items", "enum", "const", "allOf", "anyOf", "oneOf", "not",
}


def _dedup(seq: List[str]) -> List[str]:
    seen = set()
    out = []
    for x in seq:
        if isinstance(x, str) and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def resolve_contract(output_contract: Any) -> Tuple[List[str], str, List[str]]:
    """Return (fields, shape, warnings)."""
    warnings: List[str] = []

    if output_contract is None:
        return [], "missing", ["output_contract absent from case.json"]

    # Shape 1: string array
    if isinstance(output_contract, list):
        fields = _dedup([x for x in output_contract if isinstance(x, str)])
        non_str = [x for x in output_contract if not isinstance(x, str)]
        if non_str:
            warnings.append(f"ignored {len(non_str)} non-string array element(s)")
        shape = "array" if fields else "unknown"
        if not fields:
            warnings.append("array contract carried no string field names")
        return fields, shape, warnings

    if isinstance(output_contract, dict):
        req = output_contract.get("required")
        fld = output_contract.get("fields")
        props = output_contract.get("properties")

        declared: List[str] = []
        if isinstance(req, list):
            declared += [x for x in req if isinstance(x, str)]
        elif req is not None:
            warnings.append("`required` present but not a list; ignored")
        if isinstance(fld, list):
            declared += [x for x in fld if isinstance(x, str)]
        prop_keys: List[str] = []
        if isinstance(props, dict):
            prop_keys = [k for k in props.keys() if k not in SCHEMA_KEYWORDS]
        elif props is not None:
            warnings.append("`properties` present but not an object; ignored")

        if declared or prop_keys:
            return _dedup(declared + prop_keys), "schema", warnings

        # Shape 3/4: path map -> keys whose values are strings
        path_keys = [
            k for k, v in output_contract.items()
            if isinstance(v, str) and k not in SCHEMA_KEYWORDS
        ]
        if path_keys:
            return _dedup(path_keys), "path-map", warnings

        warnings.append("object contract matched no known shape")
        return [], "unknown", warnings

    warnings.append(f"unrecognised output_contract type: {type(output_contract).__name__}")
    return [], "unknown", warnings


def resolve_case(case: Dict[str, Any]) -> Dict[str, Any]:
    """Resolve a parsed case.json object into a reviewable summary."""
    fields, shape, warnings = resolve_contract(case.get("output_contract"))
    case_id = case.get("case_id")
    return {
        "case_id": case_id,
        "shape": shape,
        "fields": fields,
        "field_count": len(fields),
        "has_case_id_field": "case_id" in fields,
        "warnings": warnings,
    }


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Resolve output_contract field names.")
    ap.add_argument("case_json", help="path to a case.json")
    args = ap.parse_args()
    with open(args.case_json, "r", encoding="utf-8") as fh:
        case = json.load(fh)
    print(json.dumps(resolve_case(case), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
