#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline regression probes for the v0.2.0 coverage engine."""
import json, os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
CAND = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(CAND, "scripts"))
import coverage_analysis as E

fails, checks = [], []

def ok(name, cond, detail=""):
    checks.append(name)
    if not cond:
        fails.append("%s %s" % (name, detail))

def run(case, name, tmp):
    d = os.path.join(tmp, name)
    os.makedirs(d, exist_ok=True)
    cp = os.path.join(d, "case.json")
    with open(cp, "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    out = os.path.join(d, "out")
    rc = subprocess.call([sys.executable, os.path.join(CAND, "scripts", "coverage_analysis.py"),
                          "--case", cp, "--out", out],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    sc = subprocess.run([sys.executable, os.path.join(CAND, "scripts", "selfcheck.py"),
                         "--result", os.path.join(out, "result.json"), "--case", cp],
                        capture_output=True, text=True)
    return res, sc.returncode, sc.stdout, sc.stderr

tmp = tempfile.mkdtemp(prefix="cov-probes-")
try:
    # 1. year normalisation
    ok("year bool rejected", E.to_year(True) is None and E.to_year(False) is None)
    ok("year decimal rejected", E.to_year(2020.5) is None)
    ok("year float integral accepted", E.to_year(2020.0) == 2020)
    ok("year int/str accepted", E.to_year(2020) == 2020 and E.to_year("2020") == 2020)
    ok("year date string accepted", E.to_year("2020-05-01") == 2020)
    ok("year bool not treated as 1", E.to_year(True) != 1)

    # 2. unicode / greek / short digits
    ok("NFC/NFD titles equal",
       E.norm_title("Caf\u00e9 \u03b1\u03b2 effects") == E.norm_title("Cafe\u0301 alpha beta effects"))
    ok("Greek maps to names", "alpha" in E.norm_title_tokens("\u03b1\u03b2 study") and
       "beta" in E.norm_title_tokens("\u03b1\u03b2 study"))
    ok("IL-2 vs IL-6 distinct",
       E.norm_title("IL-2 therapy") != E.norm_title("IL-6 therapy"))
    ok("IL-2 keeps distinguishing digit token",
       "2" in E.norm_title_tokens("IL-2 therapy") and
       "6" in E.norm_title_tokens("IL-6 therapy"))

    # 3. DOI normalisation
    ok("DOI percent-decode", E.norm_doi("https://doi.org/10.1000%2FABC.123.") == "10.1000/abc.123")
    ok("DOI balanced parens preserved", E.norm_doi("10.1000/foo(bar)") == "10.1000/foo(bar)")
    ok("DOI unmatched paren stripped", E.norm_doi("(10.1000/foo)") == "10.1000/foo")
    ok("DOI placeholder empty", E.norm_doi("N/A") == "" and E.norm_doi("None") == "")

    # 4. explicit empty retrieval set = present, coverage 0 (not missing)
    base_case = {
        "case_id": "PROBE-EMPTY-RET",
        "reference_set": [{"id": "R1", "title": "Alpha melanoma study", "year": 2020,
                           "source": "EuropePMC", "doi": "10.1/a"}],
        "retrieved": [],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "alpha melanoma", "fields": ["title"],
                     "year_from": 2010, "year_to": 2022}],
        "output_contract": {"coverage_rate": "number coverage rate",
                            "missed_ids": "list of missed reference ids",
                            "query_log": "list of queries",
                            "custom_string": "string summary"},
    }
    res, rc, sc, se = run(base_case, "empty_ret", tmp)
    ok("explicit empty retrieval is computable", res["coverage"]["computable"] is True,
       str(res["coverage"].get("computable")))
    ok("explicit empty retrieval coverage 0", res["coverage"]["coverage_rate"] == 0.0)
    ok("explicit empty retrieval no missing-retrieval error",
       not any("retrieval/retrieved field not found" in e for e in res["status"]["errors"]))
    ok("contract numeric coverage_rate adapted",
       isinstance(res.get("coverage_rate"), (int, float)) and res["coverage_rate"] == 0.0)
    ok("contract missed_ids is list", isinstance(res.get("missed_ids"), list) and
       res.get("missed_ids") == ["R1"])
    ok("contract query_log is list", isinstance(res.get("query_log"), list) and
       len(res.get("query_log")) == 1)
    ok("contract custom string is str", isinstance(res.get("custom_string"), str))
    ok("empty-retrieval selfcheck passes", rc == 0, sc + se)

    # 5. missing retrieval field entirely -> not computable, null rate, explicit error
    c2 = dict(base_case); c2["case_id"] = "PROBE-MISSING-RET"
    c2.pop("retrieved")
    res, rc, sc, se = run(c2, "missing_ret", tmp)
    ok("missing retrieval not computable", res["coverage"]["computable"] is False)
    ok("missing retrieval rate null", res["coverage"]["coverage_rate"] is None)
    ok("missing retrieval error explicit",
       any("retrieval/retrieved field not found" in e for e in res["status"]["errors"]))
    ok("missing retrieval selfcheck passes", rc == 0, sc + se)

    # 6. dedupe / conflict / unusable dominance
    c3 = {
        "case_id": "PROBE-DEDUPE",
        "reference_set": [
            {"id": "A", "title": "Same Work Title", "year": 2020, "authors": ["Smith J"],
             "doi": "10.1/a", "source": "EuropePMC"},
            {"id": "B", "title": "Same Work Title", "year": 2020, "authors": ["Smith J"],
             "doi": "10.1/a", "availability": "retracted", "source": "EuropePMC"},
            {"id": "C", "title": "Same Work Title", "year": 2020, "authors": ["Smith J"],
             "doi": "10.1/a2", "source": "EuropePMC"},
            {"id": "D", "title": "No Identifier Title", "year": 2019, "authors": ["Lee K"],
             "source": "EuropePMC"},
            {"id": "E", "title": "No Identifier Title", "year": 2019, "authors": ["Lee K"],
             "source": "EuropePMC"},
        ],
        "retrieved": [],
        "queries": [],
    }
    res, rc, sc, se = run(c3, "dedupe", tmp)
    rs = res["reference_set"]
    ok("same-DOI safe duplicate merged", rs["frozen_count"] == 3, str(rs["frozen_count"]))
    ok("title-author-year duplicate merged",
       any(d["dropped"] == "E" for d in rs["duplicates_merged"]))
    ok("identifier conflict kept as conflict",
       len(rs["identifier_conflicts"]) == 1 and
       {rs["identifier_conflicts"][0]["kept"], rs["identifier_conflicts"][0]["other"]} == {"A", "C"})
    kept = [x for x in rs["items"] if x["id"] == "A"][0]
    ok("unusable dominates merged duplicate", kept["unusable"] is True and
       "A" in rs["unusable_ids"])
    ok("conflict record not merged", any(x["id"] == "C" for x in rs["items"]))
    ok("dedupe selfcheck passes", rc == 0, sc + se)

    # 7. cross-database query contamination
    c4 = {
        "case_id": "PROBE-PERDB",
        "reference_set": [{"id": "R1", "title": "Alpha beta gamma trial", "year": 2020,
                           "source": "EuropePMC", "doi": "10.1/p"}],
        "retrieved": [],
        "queries": [
            {"query_id": "Q1", "database": "EuropePMC", "expression": "alpha AND delta",
             "fields": ["title"]},
            {"query_id": "Q2", "database": "Crossref", "expression": "beta",
             "fields": ["title"]},
        ],
    }
    r1, rc1, sc1, se1 = run(c4, "perdb1", tmp)
    g1 = r1["gaps"]["items"][0]["reason"]
    c5 = json.loads(json.dumps(c4)); c5["case_id"] = "PROBE-PERDB-2"
    c5["queries"][1]["expression"] = "alpha AND beta AND gamma"
    r2, rc2, sc2, se2 = run(c5, "perdb2", tmp)
    g2 = r2["gaps"]["items"][0]["reason"]
    ok("cross-db query change does not alter gap reason",
       g1 == g2 == "term_variant_miss", "%s -> %s" % (g1, g2))
    ok("per-db selfcheck passes", rc1 == 0 and rc2 == 0, sc1 + sc2)

    # 8. negation
    c6 = {
        "case_id": "PROBE-NEGATION",
        "reference_set": [{"id": "R1", "title": "Melanoma resistance mechanisms",
                           "year": 2020, "source": "EuropePMC", "doi": "10.1/n"}],
        "retrieved": [],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "melanoma AND NOT resistance",
                     "fields": ["title"]}],
    }
    res, rc, sc, se = run(c6, "negation", tmp)
    g = res["gaps"]["items"][0]
    ok("negation attributed as term_variant_miss", g["reason"] == "term_variant_miss")
    ok("negation evidence flags excluded term",
       g["evidence"].get("excluded_by_negation") is True and
       "resistance" in (g["evidence"].get("negated_terms_present") or []))

    # 9. proximity
    p = E.parse_expression('"gut microbiome"~0')
    m_ok, _ = E.expression_matches(p, E.norm_title_tokens("gut microbiome study"))
    m_bad, det = E.expression_matches(p, E.norm_title_tokens("gut melanoma microbiome"))
    ok("proximity phrase adjacent matches", m_ok)
    ok("proximity phrase separated fails", (not m_bad) and bool(det.get("proximity_failed")))

    # 10. AND/OR clause semantics
    p = E.parse_expression("alpha AND beta OR gamma")
    ok("AND/OR clause match", E.expression_matches(p, ["alpha", "beta"])[0] and
       E.expression_matches(p, ["gamma"])[0] and
       not E.expression_matches(p, ["alpha"])[0])

    # 11. abstract-only field limitation + verified supplementary gain
    c7 = {
        "case_id": "PROBE-ABSTRACT",
        "reference_set": [{"id": "R1", "title": "Melanoma response",
                           "year": 2020, "source": "EuropePMC", "doi": "10.1/abs",
                           "abstract": "gut microbiome immunotherapy"}],
        "retrieved": [],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "melanoma response gut microbiome immunotherapy",
                     "fields": ["title"]}],
    }
    res, rc, sc, se = run(c7, "abstract", tmp)
    g = res["gaps"]["items"][0]
    ok("abstract-only miss is field_limitation", g["reason"] == "field_limitation",
       g["reason"])
    ok("field limitation supplementary gain verified 1",
       res["supplementary_search"]["total_marginal_gain"] == 1 and
       res["supplementary_search"]["rounds"][0]["newly_retrieved"] == ["R1"])
    ok("abstract selfcheck passes", rc == 0, sc + se)

    # 12. same identifier different titles -> deterministic, order independent result
    c8 = {
        "case_id": "PROBE-SAME-ID",
        "reference_set": [{"id": "R1", "title": "Target title one", "year": 2020,
                           "source": "EuropePMC", "doi": "10.1/same"}],
        "retrieved": [
            {"id": "H1", "title": "Other title alpha", "year": 2020, "database": "EuropePMC",
             "doi": "10.1/same", "query_id": "Q1"},
            {"id": "H2", "title": "Target title one", "year": 2020, "database": "EuropePMC",
             "doi": "10.1/same", "query_id": "Q1"},
        ],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "target title one", "fields": ["title"]}],
    }
    rA, rcA, scA, seA = run(c8, "sameid_a", tmp)
    c9 = json.loads(json.dumps(c8)); c9["case_id"] = "PROBE-SAME-ID-B"
    c9["retrieved"].reverse()
    rB, rcB, scB, seB = run(c9, "sameid_b", tmp)
    ok("same-identifier match strict and deterministic",
       rA["coverage"]["strict_hits"] == 1 and rB["coverage"]["strict_hits"] == 1 and
       rA["coverage"]["per_reference"][0]["match"].get("record_id") ==
       rB["coverage"]["per_reference"][0]["match"].get("record_id"))
    ok("ambiguous same-key candidates recorded",
       len(rA["coverage"]["per_reference"][0]["match"].get(
           "ambiguous_same_key_candidates", [])) >= 1)

    # 13. empty reference set renders placeholder without crash
    c10 = {"case_id": "PROBE-EMPTY-REFS", "reference_set": [], "retrieved": [],
           "queries": []}
    res, rc, sc, se = run(c10, "empty_refs", tmp)
    ok("empty reference set has null coverage", res["coverage"]["coverage_rate"] is None)
    ok("empty reference set renders placeholder previews",
       res["artifacts"].get("coverage_matrix_png") and
       res["artifacts"].get("coverage_report_pdf"))
    ok("empty reference set selfcheck passes", rc == 0, sc + se)

    # 14. fixture determinism: two runs byte-identical result.json
    outs = []
    out = os.path.join(tmp, "det")
    for i in range(2):
        subprocess.check_call([sys.executable, os.path.join(CAND, "scripts", "coverage_analysis.py"),
                               "--case", os.path.join(CAND, "examples", "fixture_case.json"),
                               "--out", out], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        outs.append(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    ok("fixture result.json byte-identical across runs", outs[0] == outs[1])

    # 15. case_id prefers inner case_id over outer id
    c11 = {"id": "OUTER-ID", "case_id": "INNER-CASE-ID",
           "reference_set": [], "retrieved": [], "queries": []}
    res, rc, sc, se = run(c11, "caseid", tmp)
    ok("case_id resolves declared case_id over outer id",
       res["case_id"] == "INNER-CASE-ID")

    # 16. zero-gain action not repeated; identifier action single, gain 0
    fixture_out = os.path.join(tmp, "fixture_residual")
    subprocess.check_call([sys.executable, os.path.join(CAND, "scripts", "coverage_analysis.py"),
                           "--case", os.path.join(CAND, "examples", "fixture_case.json"),
                           "--out", fixture_out],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r = json.load(open(os.path.join(fixture_out, "result.json"),
                       encoding="utf-8"))
    rounds = r["supplementary_search"]["rounds"]
    id_rounds = [x for x in rounds if x["trigger_gap_class"] == "identifier_anomaly"]
    ok("fixture identifier action appears once with gain 0",
       len(id_rounds) == 1 and id_rounds[0]["marginal_gain"] == 0)
    ok("fixture residual separates actionable and unusable",
       r["supplementary_search"]["residual_actionable"] == ["R10"] and
       r["supplementary_search"]["residual_unusable"] == ["R11"])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("PROBES: %d checks" % len(checks))
for c in checks:
    print("  ok  %s" % c)
if fails:
    print("\nFAILED: %d" % len(fails))
    for f in fails:
        print("  FAIL %s" % f)
    sys.exit(1)
print("\nALL REGRESSION PROBES PASS")
