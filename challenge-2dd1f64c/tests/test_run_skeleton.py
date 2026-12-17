#!/usr/bin/env python3
"""Self-test: `run.py` writes a contract-complete, parseable result.json.

For each contract shape (and real corpus case), build a synthetic/temp case,
invoke run.py, and assert the produced result.json contains case_id plus every
resolved contract field. Also asserts the input-error fallback stays parseable.

Usage: python3 tests/test_run_skeleton.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve()
SCRIPTS = HERE.parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from contract_parse import resolve_contract  # noqa: E402

# Depth is not stable (the Skill is copied between attempts): walk up to the dir
# containing `works/` rather than hardcoding a parent index.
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
CORPUS_ROOT = Path(_os.environ.get("CORPUS_ROOT", DETECTED_ROOT))

CASES = [
    ("array", {"case_id": "case-arr", "output_contract": ["case_id", "status", "papers", "sources", "uncertainty"]}),
    ("required-dict", {"case_id": "case-req", "output_contract": {"required": ["case_id", "status", "screens"]}}),
    ("json-schema", {"case_id": "case-js", "output_contract": {"type": "object", "required": ["case_id", "records"], "properties": {"records": {"type": "array"}}}}),
    ("path-map", {"case_id": "case-pm", "output_contract": {"result": "result.json", "screening": "screening.csv"}}),
    ("properties-only", {"case_id": "case-po", "output_contract": {"type": "object", "properties": {"case_id": {"type": "string"}, "artifacts": {"type": "array"}}}}),
]


def run_one(label: str, case: dict) -> bool:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        case_path = td / "case.json"
        out_path = td / "out" / "result.json"
        case_path.write_text(json.dumps(case), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "run.py"), "--case", str(case_path), "--out", str(out_path)],
            capture_output=True, text=True,
        )
        if proc.returncode != 0 or not out_path.is_file():
            print(f"[FAIL] {label}: exit={proc.returncode} stderr={proc.stderr.strip()}")
            return False
        result = json.loads(out_path.read_text(encoding="utf-8"))  # must parse
        fields, shape, _ = resolve_contract(case.get("output_contract"))
        missing = [f for f in fields if f not in result]
        ok = not missing and result.get("case_id") == case["case_id"]
        print(f"[{'PASS' if ok else 'FAIL'}] {label}: shape={shape} fields={fields} "
              f"case_id={result.get('case_id')}")
        if missing:
            print(f"        MISSING fields in result.json: {missing}")
        return ok


def main() -> int:
    ok = True
    print("-- synthetic contract shapes through run.py --")
    for label, case in CASES:
        ok &= run_one(label, case)

    print("\n-- real corpus case.json through run.py (OPTIONAL probe) --")
    # Opportunistic cross-checks against other Works' inputs. NOT fatal: the
    # shipped Skill must pass on any machine and must not depend on
    # author-personal paths. Fatal coverage is the synthetic block above.
    for rel in [
        "works/citation-management-round2-20261106/evidence/v72-e2e-20261111/input/case.json",
        "works/latex-writing-round2-20261106/evidence/round44-codex-ab/a-author/input/case.json",
        "works/product-period-3-case/reading/children/阅读07/staging/replay-alias-contract/input/case.json",
    ]:
        p = CORPUS_ROOT / rel
        if not p.is_file():
            print(f"[SKIP] optional corpus probe absent ({rel})")
            continue
        ok &= run_one(Path(rel).parent.name, json.loads(p.read_text(encoding="utf-8")))

    print("\n-- input-error fallback --")
    with tempfile.TemporaryDirectory() as td:
        out_path = Path(td) / "result.json"
        subprocess.run([sys.executable, str(SCRIPTS / "run.py"), "--case",
                        str(Path(td) / "nope.json"), "--out", str(out_path)], capture_output=True)
        try:
            r = json.loads(out_path.read_text(encoding="utf-8"))
            good = r.get("status") == "input_error" and r.get("case_id") == "input_error"
        except Exception as exc:
            good = False
            r = {"error": str(exc)}
        print(f"[{'PASS' if good else 'FAIL'}] fallback: {json.dumps(r, ensure_ascii=False)[:160]}")
        ok &= good

    print("\nRESULT:", "ALL PASS" if ok else "FAILURES PRESENT")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
