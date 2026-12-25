#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline regression probes for the v0.2.1 coverage engine."""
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

def run(case, name, tmp, extra_args=None):
    d = os.path.join(tmp, name)
    os.makedirs(d, exist_ok=True)
    cp = os.path.join(d, "case.json")
    with open(cp, "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    out = os.path.join(d, "out")
    cmd = [sys.executable, os.path.join(CAND, "scripts", "coverage_analysis.py"),
           "--case", cp, "--out", out]
    if extra_args:
        cmd.extend(extra_args)
    rc = subprocess.call(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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

    # 17. boolean AST grouping, local NOT, quoted phrase, field boundary
    def m(expr, words):
        ref = {"title": "study " + " ".join(words), "year": 2020}
        return E._query_matches_ref({"expression": expr, "fields": ["title"]},
                                    ref)
    ok("local NOT keeps independent OR branch",
       m("(biomarker NOT animal) OR pulmonary", ["pulmonary", "animal"])[0] and
       not m("(biomarker NOT animal) OR pulmonary",
             ["biomarker", "animal"])[0])
    ok("global NOT excludes matched branch",
       not m("(biomarker OR pulmonary) NOT animal",
             ["pulmonary", "animal"])[0])
    ok("grouped AND requires all conjuncts",
       not m("(biomarker OR pulmonary) AND adult", ["biomarker"])[0] and
       m("(biomarker OR pulmonary) AND adult", ["biomarker", "adult"])[0])
    ok("NOT group/chain excludes each negated term",
       not m("biomarker NOT (pediatric OR animal)",
             ["biomarker", "pediatric"])[0] and
       not m("biomarker NOT pediatric NOT animal",
             ["biomarker", "animal"])[0])
    ok("NOT and minus prefix parse",
       m("NOT animal", ["biomarker"])[0] and
       m("-animal OR pulmonary", ["pulmonary", "animal"])[0])
    ok("quoted phrase requires order and adjacency",
       m('"gut microbiome"', ["gut", "microbiome"])[0] and
       not m('"gut microbiome"', ["gut", "melanoma", "microbiome"])[0] and
       not m('"gut microbiome"', ["microbiome", "gut"])[0])
    ref_cf = {"title": "Gut", "abstract": "Microbiome study", "year": 2020}
    ok("phrase does not cross field boundary",
       not E._query_matches_ref({"expression": '"gut microbiome"~0',
                                 "fields": ["title", "abstract"]},
                                ref_cf)[0])
    ok("AND terms may span fields",
       E._query_matches_ref({"expression": "gut AND microbiome",
                             "fields": ["title", "abstract"]}, ref_cf)[0])

    # 18. causal negation attribution and field-extension attribution
    c_local = {"case_id": "PROBE-AST-LOCAL",
               "reference_set": [{"id": "R1",
                                  "title": "study pulmonary animal",
                                  "year": 2020, "source": "EuropePMC",
                                  "doi": "10.1/ast1"}],
               "retrieved": [],
               "queries": [{"query_id": "Q1", "database": "EuropePMC",
                            "expression": "(biomarker NOT animal) OR pulmonary",
                            "fields": ["title"], "year_from": 2010,
                            "year_to": 2022}]}
    r, rc, sc, se = run(c_local, "ast_local", tmp)
    g = r["gaps"]["items"][0]
    ok("independent OR branch match is not negation exclusion",
       g["reason"] == "source_or_log_incompleteness" and
       not g["evidence"].get("excluded_by_negation"))
    c_notreal = json.loads(json.dumps(c_local))
    c_notreal["case_id"] = "PROBE-AST-NOTREAL"
    c_notreal["reference_set"][0]["title"] = "study animal"
    r, rc2, sc, se = run(c_notreal, "ast_notreal", tmp)
    g = r["gaps"]["items"][0]
    ok("negated term alone is not causal exclusion",
       g["reason"] == "term_variant_miss" and
       not g["evidence"].get("excluded_by_negation"))
    c_nested = {"case_id": "PROBE-AST-FIELD",
                "reference_set": [{"id": "R1", "title": "melanoma outcomes",
                                   "abstract": "melanoma biomarker",
                                   "year": 2020, "source": "EuropePMC",
                                   "doi": "10.1/ast2"}],
                "retrieved": [],
                "queries": [{"query_id": "Q1", "database": "EuropePMC",
                             "expression": "(biomarker OR pulmonary) AND adult",
                             "fields": ["title"], "year_from": 2010,
                             "year_to": 2022}]}
    r, rc3, sc, se = run(c_nested, "ast_field", tmp)
    g = r["gaps"]["items"][0]
    field_rounds = [x for x in r["supplementary_search"]["rounds"]
                    if x["trigger_gap_class"] == "field_limitation"]
    ok("field extension requires full original grouping",
       g["reason"] == "term_variant_miss" and
       not any("R1" in (x.get("newly_retrieved") or [])
               for x in field_rounds))

    # 19. original-query-satisfied record is log_verification, not net gain
    c_log = {
        "case_id": "PROBE-LOG-SPLIT",
        "reference_set": [
            {"id": "R1", "title": "alpha beta", "year": 2020,
             "source": "EuropePMC", "doi": "10.1/log1"},
            {"id": "R2", "title": "alpha extra", "year": 2020,
             "source": "EuropePMC", "doi": "10.1/log2"},
        ],
        "retrieved": [],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "alpha AND beta", "fields": ["title"],
                     "year_from": 2010, "year_to": 2022}],
    }
    r_fwd, rc_fwd, sc_fwd, se_fwd = run(c_log, "log_split_fwd", tmp)
    r_rev, rc_rev, sc_rev, se_rev = run(
        c_log, "log_split_rev", tmp, ["--supplementary-order", "reverse"])
    for r in (r_fwd, r_rev):
        sup = r["supplementary_search"]
        ok("original-query-satisfied is log_verified not new",
           sup["log_verification_ids"] == ["R1"] and
           sup["newly_retrieved_ids"] == ["R2"] and
           sup["total_marginal_gain"] == 1)
        ok("log-only action reports zero marginal gain",
           all(rr["marginal_gain"] == len(rr["newly_retrieved"]) for rr in sup["rounds"]) and
           any(rr["log_verification_ids"] == ["R1"] and rr["marginal_gain"] == 0
               for rr in sup["rounds"]))
    ok("log split forward/reverse invariant",
       r_fwd["supplementary_search"]["newly_retrieved_ids"] ==
       r_rev["supplementary_search"]["newly_retrieved_ids"] and
       r_fwd["supplementary_search"]["residual_missed"] ==
       r_rev["supplementary_search"]["residual_missed"] and
       rc_fwd == 0 and rc_rev == 0, sc_fwd + se_fwd + sc_rev + se_rev)

    # 20. overlap across classes: first attribution only, order-independent union
    c_overlap = {
        "case_id": "PROBE-NET-OVERLAP",
        "reference_set": [
            {"id": "R1", "title": "alpha gamma extra", "year": 2020,
             "source": "EuropePMC", "doi": "10.1/ov1"},
            {"id": "R2", "title": "alpha gamma", "year": 2001,
             "source": "EuropePMC", "doi": "10.1/ov2"},
        ],
        "retrieved": [],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "omega", "fields": ["title"],
                     "year_from": 2010, "year_to": 2022}],
    }
    r_fwd, rc_fwd, sc_fwd, se_fwd = run(c_overlap, "overlap_fwd", tmp)
    r_rev, rc_rev, sc_rev, se_rev = run(
        c_overlap, "overlap_rev", tmp, ["--supplementary-order", "reverse"])
    sf, sr = r_fwd["supplementary_search"], r_rev["supplementary_search"]
    ok("overlap credited once with union invariant",
       sf["total_marginal_gain"] == 2 and
       sorted(sf["newly_retrieved_ids"]) == ["R1", "R2"] and
       sum(x["marginal_gain"] for x in sf["rounds"]) == 2 and
       sf["residual_missed"] == [] and sr["residual_missed"] == [] and
       sr["total_marginal_gain"] == 2 and
       sorted(sr["newly_retrieved_ids"]) == ["R1", "R2"])
    ok("overlap first attribution changes with order",
       sf["newly_retrieved_attribution"]["R1"]["trigger_gap_class"] ==
       "term_variant_miss" and
       sr["newly_retrieved_attribution"]["R1"]["trigger_gap_class"] ==
       "time_window_truncation" and
       sr["newly_retrieved_attribution"]["R2"]["trigger_gap_class"] ==
       "time_window_truncation")
    ok("overlap selfcheck passes", rc_fwd == 0 and rc_rev == 0,
       sc_fwd + se_fwd + sc_rev + se_rev)

    # 21. identity-pending and unusable are never counted as new hits
    c_neg = {
        "case_id": "PROBE-NET-IDENTITY",
        "reference_set": [
            {"id": "R1", "title": "alpha beta", "year": 2020,
             "source": "EuropePMC"},
            {"id": "R2", "title": "alpha extra", "year": 2020,
             "source": "EuropePMC", "doi": "10.1/neg2"},
            {"id": "R3", "title": "alpha beta retracted", "year": 2020,
             "source": "EuropePMC", "doi": "10.1/neg3",
             "availability": "retracted"},
        ],
        "retrieved": [],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "alpha AND beta", "fields": ["title"],
                     "year_from": 2010, "year_to": 2022}],
    }
    r_neg, rc_neg, sc_neg, se_neg = run(c_neg, "identity_skip", tmp)
    sn = r_neg["supplementary_search"]
    ok("identity-pending and unusable never counted as new",
       sn["newly_retrieved_ids"] == ["R2"] and
       "R1" not in sn["newly_retrieved_ids"] and
       "R3" not in sn["newly_retrieved_ids"] and
       sn["residual_actionable"] == ["R1"] and
       sn["residual_unusable"] == ["R3"])
    ok("identity-pending does not change stop code consistency",
       sn["stop_reason_code"] == "actionable_residual_unresolved" and
       sn["residual_actionable_classes"] == ["identifier_anomaly"])
    ok("identity skip selfcheck passes", rc_neg == 0, sc_neg + se_neg)

    # 22. field-positive control preserves original expression/constraints
    c_field = {
        "case_id": "PROBE-NET-FIELD",
        "reference_set": [
            {"id": "R1", "title": "delta response",
             "abstract": "alpha gamma", "year": 2020,
             "source": "EuropePMC", "doi": "10.1/fld1"},
            {"id": "R2", "title": "alpha", "abstract": "beta",
             "year": 2020, "source": "EuropePMC", "doi": "10.1/fld2"},
        ],
        "retrieved": [],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "(alpha OR beta) AND gamma",
                     "fields": ["title"],
                     "year_from": 2010, "year_to": 2022}],
    }
    r_fld, rc_fld, sc_fld, se_fld = run(c_field, "field_control", tmp)
    sfld = r_fld["supplementary_search"]
    fld_round = next(x for x in sfld["rounds"]
                     if x["trigger_gap_class"] == "field_limitation")
    ok("field-positive control keeps exact query and only matches full constraint",
       fld_round["new_query"]["expression"] == "(alpha OR beta) AND gamma" and
       fld_round["new_query"]["fields"] == ["title", "abstract"] and
       fld_round["newly_retrieved"] == ["R1"])
    ok("field-positive leftover R2 retrieved by its own term action, not field",
       sfld["total_marginal_gain"] == 2 and
       sfld["newly_retrieved_attribution"]["R2"]["trigger_gap_class"] ==
       "term_variant_miss" and
       "R2" not in fld_round["newly_retrieved"] and
       "R1" in fld_round["newly_retrieved"])
    ok("field control selfcheck passes", rc_fld == 0, sc_fld + se_fld)

    # 23. complete identity-conflict export, review queue and CSV linkage
    c_ic_base = {
        "case_id": "PROBE-CONFLICT-EMPTY",
        "reference_set": [{"id": "R1", "title": "alpha beta", "year": 2020,
                           "authors": ["Ann A"], "source": "EuropePMC",
                           "doi": "10.1/conf1"}],
        "retrieved": [{"record_id": "D1", "database": "EuropePMC",
                       "query_id": "Q1", "title": "alpha beta",
                       "authors": ["Ann A"], "year": 2020,
                       "doi": "10.1/conf1"}],
        "queries": [{"query_id": "Q1", "database": "EuropePMC",
                     "expression": "alpha beta", "fields": ["title"],
                     "year_from": 2010, "year_to": 2022}],
    }
    r_ic0, rc_ic0, sc_ic0, se_ic0 = run(c_ic_base, "conflict_empty", tmp)
    ic0 = r_ic0["identity_conflicts"]
    with open(r_ic0["artifacts"]["identity_conflicts_csv"], encoding="utf-8") as fh:
        ic0_rows = fh.read().strip().splitlines()
    ok("no-conflict control exports empty conflict list and header-only CSV",
       ic0["count"] == 0 and ic0["items"] == [] and len(ic0_rows) == 1 and
       r_ic0["closed_loop_review"]["review_queue"] == [] and rc_ic0 == 0,
       sc_ic0 + se_ic0)

    c_ic_pmid = json.loads(json.dumps(c_ic_base))
    c_ic_pmid["case_id"] = "PROBE-CONFLICT-PMID"
    c_ic_pmid["reference_set"][0]["pmid"] = "111"
    c_ic_pmid["retrieved"][0]["pmid"] = "111"
    c_ic_pmid["retrieved"].append({
        "record_id": "DX", "database": "Crossref", "query_id": "Q2",
        "title": "alpha beta", "authors": ["Ann A"], "year": 2020,
        "doi": "10.1/conf1", "pmid": "222"})
    r_icp, rc_icp, sc_icp, se_icp = run(c_ic_pmid, "conflict_pmid", tmp)
    icp = r_icp["identity_conflicts"]
    it = icp["items"][0] if icp["count"] == 1 else {}
    rq = r_icp["closed_loop_review"]["review_queue"]
    ok("strict hit preserved beside PMID conflict and exported completely",
       r_icp["coverage"]["strict_hits"] == 1 and
       r_icp["coverage"]["per_reference"][0]["status"] == "strict_hit" and
       it.get("kind") == "reference_vs_retrieved" and
       it.get("strict_hit_preserved") is True and
       it.get("strict_match_record_id") == "D1" and
       any(c.get("record_id") == "DX" and c.get("database") == "Crossref" and
           c.get("query_id") == "Q2" for c in it.get("candidates") or []) and
       any(f.get("field") == "pmid" and
           set(f.get("values") or []) == {"111", "222"}
           for f in it.get("conflict_fields") or []) and
       any(x["reference_id"] == "R1" and
           x["identity_conflict_ids"] == ["IC-001"] for x in rq) and
       "R1" not in r_icp["supplementary_search"]["newly_retrieved_ids"] and
       rc_icp == 0, sc_icp + se_icp)

    c_ic_double = {
        "case_id": "PROBE-CONFLICT-DOUBLE",
        "reference_set": [{"id": "R1", "title": "gamma delta", "year": 2020,
                           "authors": ["Ann A"], "source": "EuropePMC",
                           "doi": "10.1/conf9"}],
        "retrieved": [
            {"record_id": "D1", "database": "EuropePMC", "query_id": "Q1",
             "title": "gamma delta", "authors": ["Ann A"], "year": 2020,
             "doi": "10.1/conf1"},
            {"record_id": "D2", "database": "Crossref", "query_id": "Q2",
             "title": "gamma delta", "authors": ["Ann A"], "year": 2020,
             "doi": "10.1/conf2"}],
        "queries": [
            {"query_id": "Q1", "database": "EuropePMC",
             "expression": "gamma delta", "fields": ["title"],
             "year_from": 2010, "year_to": 2022},
            {"query_id": "Q2", "database": "Crossref",
             "expression": "gamma delta", "fields": ["title"],
             "year_from": 2010, "year_to": 2022}],
    }
    r_icd, rc_icd, sc_icd, se_icd = run(c_ic_double, "conflict_double", tmp)
    icd = r_icd["identity_conflicts"]
    itd = icd["items"][0] if icd["count"] == 1 else {}
    with open(r_icd["artifacts"]["identity_conflicts_csv"], encoding="utf-8") as fh:
        icd_rows = list(__import__("csv").DictReader(fh))
    ok("dual conflict candidates all exported with database and query_id",
       icd["count"] == 1 and
       r_icd["coverage"]["strict_hits"] == 0 and
       r_icd["coverage"]["per_reference"][0]["status"] ==
       "fuzzy_hit_needs_adjudication" and
       [(c["record_id"], c["database"], c["query_id"])
        for c in itd.get("candidates") or []
        if c.get("side") == "retrieved"] ==
       [("D1", "EuropePMC", "Q1"), ("D2", "Crossref", "Q2")] and
       len(icd_rows) == 3 and
       {x["record_id"] for x in icd_rows} == {"R1", "D1", "D2"} and
       rc_icd == 0, sc_icd + se_icd)

    # selfcheck must reject a tampered export or CSV
    bad = json.loads(json.dumps(r_icd))
    bad["identity_conflicts"]["items"][0]["candidates"] = [
        c for c in bad["identity_conflicts"]["items"][0]["candidates"]
        if c.get("record_id") != "D2"]
    bad_dir = os.path.join(tmp, "conflict_bad")
    os.makedirs(bad_dir, exist_ok=True)
    bad_res = os.path.join(bad_dir, "result.json")
    with open(bad_res, "w", encoding="utf-8") as fh:
        json.dump(bad, fh)
    bad_sc = subprocess.run(
        [sys.executable, os.path.join(CAND, "scripts", "selfcheck.py"),
         "--result", bad_res], capture_output=True, text=True)
    ok("selfcheck rejects conflict export with a dropped candidate",
       bad_sc.returncode != 0)

# native Crossref / EuropePMC / publisher response shapes
    ok("crossref title list normalised",
       E.norm_title_tokens(["Long-term renal outcomes after checkpoint"])
       == E.norm_title_tokens("Long-term renal outcomes after checkpoint"))
    ok("crossref family parsed as surname",
       E.author_surnames({"author": [{"given": "Ada", "family": "Keller"}]})
       == ["keller"])
    ok("crossref date-parts year extracted",
       E._year_of({"published-print": {"date-parts": [[2019, 3, 1]]}}) == 2019)
    ok("crossref issued year extracted",
       E._year_of({"issued": {"date-parts": [[2017]]}}) == 2017)
    ok("europepmc authorString parsed",
       E.author_surnames({"authorString": "Yu S, Liu T, Zhao W"})
       == ["yu", "liu", "zhao"])
    ok("europepmc pubYear extracted",
       E._year_of({"pubYear": 2005}) == 2005)

    src_case = {
        "case_id": "SRC-BOUND-PROBE",
        "reference_set": [
            {"id": "R01",
             "title": ["Long-term renal outcomes after checkpoint inhibitor therapy"],
             "author": [{"given": "Ada", "family": "Keller"},
                        {"given": "Bo", "family": "Ng"}],
             "published-print": {"date-parts": [[2019, 3, 1]]},
             "source": "Crossref", "availability": "full_text"},
            {"id": "R02",
             "title": "Microbiome and immune checkpoint blockade in lung cancer",
             "authorString": "Yu S, Liu T, Zhao W", "pubYear": 2005,
             "source": "EuropePMC", "availability": "full_text"},
        ],
        "retrieved": [
            {"record_id": "D01", "database": "Crossref",
             "title": ["Long-term renal outcomes after checkpoint inhibitor therapy"],
             "author": [{"given": "Ada", "family": "Keller"}],
             "published-print": {"date-parts": [[2019, 3, 1]]}},
        ],
        "queries": [
            {"query_id": "Q1", "database": "Crossref",
             "expression": "renal outcomes checkpoint inhibitor therapy",
             "fields": ["title"], "year_from": 2015, "year_to": 2022},
            {"query_id": "Q2", "database": "EuropePMC",
             "expression": "microbiome immune checkpoint blockade lung cancer",
             "fields": ["title"], "year_from": 2015, "year_to": 2022},
        ],
    }
    r_src, rc_src, sc_src, se_src = run(src_case, "src_bound", tmp)
    pr = {p["reference_id"]: p for p in r_src["coverage"]["per_reference"]}
    ok("identifier-less crossref ref strict-hit via title+author+year",
       pr["R01"]["status"] == "strict_hit" and
       pr["R01"]["match"]["rule"] == "title_author_year_exact" and
       pr["R01"]["year"] == 2019,
       json.dumps(pr.get("R01", {}), ensure_ascii=False))
    ok("europepmc pubYear drives time_window_truncation",
       pr["R02"]["status"] == "missed" and pr["R02"]["year"] == 2005 and
       r_src["coverage"].get("gap_taxonomy_counts", {}).get(
           "time_window_truncation") == 1 and rc_src == 0,
       sc_src + se_src)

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
