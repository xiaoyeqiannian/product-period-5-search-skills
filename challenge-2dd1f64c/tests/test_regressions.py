#!/usr/bin/env python3
"""Regression tests for the consolidated screening/ranking candidate.

Covers the defects recorded in the Work knowledge base:
  * stem-aware evidence spans for inflected word forms;
  * evidence-first ranking tie-break by distinct query terms before year;
  * declared dedup merge order (published > completeness > tier > index);
  * uncertain-reason term list is not truncated;
  * validation.pass is finalized after custom contract fields are filled.

    python3 tests/test_regressions.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from screen_rank import (  # noqa: E402
    _find_spans,
    _stem,
    build_result,
    deduplicate,
)

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" :: {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def rec(record_id: str, index: int, title: str, decision: str,
        abstract_present: bool = True, year=None, venue=None, doi=None,
        authors=None) -> dict:
    return {
        "record_id": record_id,
        "index": index,
        "title": title,
        "abstract_present": abstract_present,
        "decision": decision,
        "year": year,
        "venue": venue,
        "doi": doi,
        "authors": authors,
        "evidence": [],
        "source_locator": f"case.json::records[{index}]::title",
        "reason": "test",
    }


def test_stem_spans() -> None:
    text = "Evidence from Vitamin D Therapies in adults"
    term = _stem("therapies")
    spans = _find_spans(text, [term])
    check("stem-aware span finds inflected token",
          term == "therapy" and len(spans) == 1, f"term={term} spans={spans}")
    if spans:
        start = text.index("Therapies")
        check("span covers the inflected word",
              spans[0]["start"] == start and spans[0]["end"] == start + len("Therapies"),
              f"{spans[0]['start']}-{spans[0]['end']}")
        check("span snippet contains original inflection",
              "Therapies" in spans[0]["snippet"], spans[0]["snippet"])
    no_hit = _find_spans("Other words only", [term])
    check("stem span does not fabricate a hit", no_hit == [], str(no_hit))


def test_tie_break() -> None:
    case = {
        "case_id": "REG-TIE",
        "research_question": "graph neural",
        "candidates": [
            dict(record_id="A", title="Graph model", abstract="Graph data", year=2025),
            dict(record_id="B", title="Graph study", abstract="Neural data", year=2019),
            dict(record_id="C", title="Neural model", abstract="Graph data", year=2018),
            dict(record_id="D", title="Neural study", abstract="Graph data", year=2018),
        ],
    }
    result = build_result(case)
    order = [r["record_id"] for r in result["ranked"]]
    check("distinct query terms beat newer year on a full tie",
          order == ["B", "C", "D", "A"], str(order))
    check("ranking text declares the distinct-term key",
          "distinct query terms desc" in result["ranking"]["tie_break"],
          result["ranking"]["tie_break"])


def test_dedup_order() -> None:
    # 1) completeness is compared before decision tier (declared rule).
    complete_exclude = rec("complete-exclude", 1, "Same title", "exclude",
                           abstract_present=True, year=2020, venue="Journal",
                           doi="10.1/x", authors="A")
    partial_keep = rec("partial-keep", 0, "Same title", "keep",
                       abstract_present=True, year=None, venue="Journal")
    canonical, payload = deduplicate([partial_keep, complete_exclude])
    chosen = canonical[0]["record_id"]
    check("completeness beats decision tier per declared merge rule",
          chosen == "complete-exclude", chosen)
    rule = canonical[0]["duplicate_group"]["merge_rule"]
    check("merge rule text matches implementation",
          rule == "published-venue > completeness > decision tier > first index", rule)
    merge = payload["deduplication"]["merges"][0]
    check("decision variants recorded for merged group",
          merge.get("decision_variants") == ["exclude", "keep"], str(merge))

    # 2) equal completeness -> better decision tier wins.
    same_complete_keep = rec("same-keep", 0, "Tie title", "keep",
                             abstract_present=True, year=2020, venue="Journal")
    same_complete_exclude = rec("same-exclude", 1, "Tie title", "exclude",
                                abstract_present=True, year=2020, venue="Journal")
    canonical2, _ = deduplicate([same_complete_exclude, same_complete_keep])
    check("keep wins over exclude at equal completeness",
          canonical2[0]["record_id"] == "same-keep", canonical2[0]["record_id"])

    # 3) published venue still outranks a more complete preprint.
    preprint = rec("preprint", 0, "Venue title", "keep", abstract_present=True,
                   year=2020, venue="medRxiv", doi="10.1/x", authors="A")
    published = rec("published", 1, "Venue title", "exclude",
                    abstract_present=False, year=None, venue="Journal")
    canonical3, _ = deduplicate([preprint, published])
    check("published venue outranks a more complete preprint",
          canonical3[0]["record_id"] == "published", canonical3[0]["record_id"])


def test_reason_not_truncated() -> None:
    query = "alpha beta gamma delta epsilon zeta eta theta iota kappa"
    case = {
        "case_id": "REG-REASON",
        "research_question": query,
        "candidates": [
            dict(record_id="r1", title="Alpha omega", abstract="beta", year=2020),
        ],
    }
    result = build_result(case)
    row = result["screening"][0]
    check("record is uncertain for low query-term coverage",
          row["decision"] == "uncertain", row["decision"])
    check("uncertain reason lists every matched term",
          "alpha" in row["reason"] and "beta" in row["reason"], row["reason"])


def test_custom_field_validation() -> None:
    case = {
        "case_id": "REG-CUSTOM",
        "research_question": "vitamin d respiratory infection",
        "output_contract": ["case_id", "screening", "custom_metric"],
        "candidates": [
            dict(record_id="r1", title="Vitamin D and respiratory infection",
                 abstract="Vitamin D reduces respiratory infection", year=2020),
        ],
    }
    result = build_result(case)
    check("custom contract field is present", "custom_metric" in result)
    check("custom field is recorded in validation",
          result["validation"].get("custom_fields") == ["custom_metric"],
          str(result["validation"].get("custom_fields")))
    check("validation.pass finalized after field mapping",
          result["validation"].get("pass") is True, str(result["validation"]))
    check("all_contract_fields_present is true",
          result["validation"].get("all_contract_fields_present") is True)
    check("custom field mapping is disclosed in uncertainty",
          any("custom_metric" in u for u in result["uncertainty"]),
          str(result["uncertainty"]))


def main() -> int:
    test_stem_spans()
    test_tie_break()
    test_dedup_order()
    test_reason_not_truncated()
    test_custom_field_validation()
    print()
    if FAILS:
        print(f"RESULT: {len(FAILS)} FAILED -> {FAILS}")
        return 1
    print("RESULT: ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
