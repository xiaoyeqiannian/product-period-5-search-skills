#!/usr/bin/env python3
"""Self-test: contract_parse resolves all four documented output_contract shapes.

Runs the resolver against (a) synthetic instances of the four shapes and
(b) real case.json files from the local corpus, then prints a PASS/FAIL table.
Exit 0 only if every case matches the expected field set.

Usage:
    python3 tests/test_contract_parse.py            # corpus auto-detected
    CORPUS_ROOT=/path/to/agent-workbench python3 tests/test_contract_parse.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "scripts"))
from contract_parse import resolve_contract  # noqa: E402

# tests -> skill-skeleton -> research -> challenge -> children -> search
# -> product-period-4-case -> works -> agent-workbench. The Skill is copied
# between attempts, so depth is not stable: walk up to the dir containing
# `works/` instead of hardcoding a parent index.
import os as _os


def _find_corpus_root() -> Path:
    env = _os.environ.get("CORPUS_ROOT")
    if env:
        return Path(env)
    for p in (HERE, *HERE.parents):
        if (p / "works").is_dir():
            return p
    return HERE.parents[8]


DETECTED_ROOT = _find_corpus_root()
CORPUS_ROOT = Path(os.environ.get("CORPUS_ROOT", DETECTED_ROOT))

# (label, contract object, expected fields, expected shape)
SYNTHETIC = [
    (
        "shape1 array",
        ["case_id", "status", "papers", "sources", "uncertainty"],
        ["case_id", "status", "papers", "sources", "uncertainty"],
        "array",
    ),
    (
        "shape2 required-dict",
        {"required": ["case_id", "status", "candidates"],
         "result_path": "result.json", "notes": "ignored"},
        ["case_id", "status", "candidates"],
        "schema",
    ),
    (
        "shape3 json-schema",
        {"type": "object", "required": ["case_id", "status", "screens"],
         "properties": {"case_id": {"type": "string"}, "status": {"type": "string"},
                        "screens": {"type": "array"}, "sources": {"type": "array"}},
         "additionalProperties": False},
        ["case_id", "status", "screens", "sources"],
        "schema",
    ),
    (
        "shape4 path-map",
        {"result": "result.json", "screening": "screening.csv", "notes": "notes.md"},
        ["result", "screening", "notes"],
        "path-map",
    ),
    (
        "boundary properties-only (no required)",
        {"type": "object", "properties": {"case_id": {"type": "integer"},
                                          "artifacts": {"type": "array"}}},
        ["case_id", "artifacts"],
        "schema",
    ),
    ("boundary empty", {}, [], "unknown"),
    ("boundary none", None, [], "missing"),
]

# Real files on this machine, relative to the agent-workbench repo root.
REAL = [
    ("real path-map",
     "works/citation-management-round2-20261106/evidence/v72-e2e-20261111/input/case.json",
     ["result", "manuscript", "references_md", "references_bib", "library_json"], "path-map"),
    ("real json-schema",
     "works/intro-related-work-20261104/evidence/fictional-interface-demo/case.json",
     ["case_id", "status", "manuscript", "sources", "uncertainty", "changes"], "schema"),
    ("real json-schema 2",
     "works/latex-writing-round2-20261106/evidence/round44-codex-ab/a-author/input/case.json",
     ["case_id", "status", "artifacts", "sources", "changes", "uncertainty",
      "page_count", "rendered_page_count", "build"], "schema"),
    ("real required-dict no type",
     "works/translation-skill-20261104/round2/recovery-20261107T150542Z/tests/case.json",
     ["case_id", "translation", "glossary", "uncertainties", "artifacts", "status"], "schema"),
    ("real properties-only",
     "works/latex-writing-round2-20261106/evidence/round25-path-boundary/a/source-link/case.json",
     ["case_id", "artifacts"], "schema"),
    ("real string array",
     "works/product-period-3-case/reading/children/阅读07/staging/replay-alias-contract/input/case.json",
     ["case_id", "status", "formulas", "symbol_ledger", "derivation",
      "numeric_check", "sources", "uncertainty"], "array"),
]


def check(label: str, contract, expected_fields, expected_shape, source: str):
    fields, shape, warnings = resolve_contract(contract)
    ok = fields == expected_fields and shape == expected_shape
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {label} ({source})")
    print(f"        shape={shape} fields={fields}")
    if warnings:
        print(f"        warnings={warnings}")
    if not ok:
        print(f"        EXPECTED shape={expected_shape} fields={expected_fields}")
    return ok


def main() -> int:
    print(f"corpus root: {CORPUS_ROOT}")
    ok = True
    print("\n-- synthetic (all four documented shapes) --")
    for label, contract, fields, shape in SYNTHETIC:
        ok &= check(label, contract, fields, shape, "synthetic")

    print("\n-- real case.json (local corpus, OPTIONAL probe) --")
    # These are opportunistic cross-checks against other Works' inputs when the
    # authoring machine happens to have them. They are deliberately NOT fatal:
    # the shipped Skill must pass on any machine and must never depend on
    # author-personal paths. Fatal coverage is the synthetic block above.
    for label, rel, fields, shape in REAL:
        p = CORPUS_ROOT / rel
        if not p.is_file():
            print(f"[SKIP] {label}: optional corpus probe absent ({rel})")
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        ok &= check(label, data.get("output_contract"), fields, shape, rel)

    print("\nRESULT:", "ALL PASS" if ok else "FAILURES PRESENT")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
