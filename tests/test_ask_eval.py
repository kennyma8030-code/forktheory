"""The Ask eval harness (eval/ask/): case validation, mechanical checks,
scoring, the baseline comparison, pacing against the server's limits, and
the judge.

No network and no database: the endpoint is a stand-in `post` function,
the judge talks to tests/fake_anthropic.py, and every case is a small one
built here and written to a temporary folder, never to eval/ask/cases/.
"""

import copy
import datetime as dt
import json
import os
import tempfile
import unittest

import requests

import fake_anthropic as fake
from fakes import ROOT  # noqa: F401  (puts the repo root on sys.path)

from eval.ask import cases, checks, client, judge, report, run, score, tasks

TODAY = dt.date(2026, 12, 4)


def make_case(**over):
    case = {
        "id": "downhill-east-village",
        "city": "FoodNYC",
        "category": "temporal",
        "messages": [{"role": "user", "content": "Which East Village places have gone downhill?"}],
        "why_hard": "Decline is a claim about time, and the area has to be held to.",
        "as_of": "2026-12-01",
        "reference": {
            "answer": " ".join(["word"] * 120),
            "facts": [
                {"id": "f1", "claim": "Scarr's is said to have slipped after moving", "weight": "must",
                 "evidence": ["t1_nwt8u6a"]},
                {"id": "f2", "claim": "About a dozen people say so", "weight": "should", "evidence": ["path:1"]},
                {"id": "f3", "claim": "Jonny's is the suggested alternative", "weight": "should",
                 "evidence": ["t1_nwt8u6a"], "note": "one commenter"},
            ],
            "places": {
                "must": [{"entity_key": "scarrs pizza", "why": "the most named"}],
                "good": [{"entity_key": "jonnys pizza", "why": "the alternative"},
                         {"entity_key": "taim", "why": "also named"}],
                "wrong": [{"entity_key": "keens steakhouse", "why": "Midtown, outside the area"}],
            },
            "must_say": ["that only a handful of comments back it"],
            "must_not_say": ["that a table is available on Saturday"],
            "path": [{"step": 1, "did": "counted decline comments by place", "sql": "select 1", "found": "12 people"},
                     {"step": 2, "did": "read the top comments", "sql": "select 2", "found": "the move"}],
        },
        "expect": {
            "outcome": "answered", "tools_required": ["search"], "tools_forbidden": [],
            "max_rounds": 6, "max_usd": 0.25,
            "path_traits": [{"id": "t1", "trait": "restricts to the East Village", "weight": "must"},
                            {"id": "t2", "trait": "reads the comments it cites", "weight": "should"}],
        },
    }
    for k, v in over.items():
        case[k] = v
    return case


def call(tool, args, status="ok", reply=None, summary="done", message=None):
    c = {"id": f"toolu_{tool}", "tool": tool, "args": args, "status": status, "summary": summary,
         "reply": reply if reply is not None else {"rows": [1, 2]}}
    if message:
        c["message"] = message
    return c


def make_body(answer="Scarr's slipped [c:t1_nwt8u6a] at [p:scarrs pizza]; try [p:jonnys pizza].",
              calls=None, outcome="answered", rounds=3, usd=0.064, removed=(), places=None, citations=None):
    calls = calls if calls is not None else [call("search", {"queries": ["gone downhill"]}),
                                             call("read", {"ids": ["t1_nwt8u6a"]})]
    waves = [{"n": i + 1, "model": {"text": "", "stop": "tool_use", "final_reason": None}, "calls": [c]}
             for i, c in enumerate(calls)]
    waves.append({"n": len(calls) + 1, "model": {"text": answer, "stop": "end_turn", "final_reason": None},
                  "calls": []})
    return {
        "answer": answer,
        "citations": citations if citations is not None else {
            "t1_nwt8u6a": {"id": "t1_nwt8u6a", "author": "JayMoots", "body": "Scarr's fell off after moving.",
                           "created_utc": "2025-12-30T22:26:19+00:00", "thread_title": "48 hours",
                           "entity_key": "scarrs pizza"}},
        "places": places if places is not None else {"scarrs pizza": {}, "jonnys pizza": {}},
        "steps": [], "usage": {"rounds": rounds, "usd": usd}, "notes": [],
        "trace": {"version": 1,
                  "totals": {"ms": 18516, "rounds": rounds, "tool_calls": len(calls), "usd": usd,
                             "outcome": outcome, "stopped": "finished"},
                  "waves": waves,
                  "citations": {"kept": [{"kind": "comment", "id": "t1_nwt8u6a"},
                                         {"kind": "place", "id": "scarrs pizza"}],
                                "removed": list(removed), "lookup_failed": False}},
    }


DOWN_WHY = "the embedding provider did not answer within 10.0 s"


def down_body(usd=0.004):
    """What /api/ask sends when search could not embed its queries."""
    body = make_body(answer="Search is having trouble right now. Please try again in a minute.",
                     calls=[call("search", {"queries": ["gone downhill"]}, status="search_unavailable",
                                 summary="Search could not run.", message=DOWN_WHY)],
                     outcome="search_unavailable", rounds=1, usd=usd, places={}, citations={})
    body["trace"]["waves"] = body["trace"]["waves"][:1]
    body["trace"]["totals"]["stopped"] = "search_unavailable"
    body["outcome"] = "search_unavailable"
    return body


def ok_record(body):
    return {"status": 200, "body": body, "seconds": 18.5, "error": None, "waited": 0, "attempts": 1}


def make_verdict(case, facts=None, traits=None, said=True, not_said=False, unsupported=(), label="answered",
                 wrong=None):
    """A raw verdict as a judge writes it. Without `wrong` it has no
    wrong_places, like every verdict written before the field existed."""
    facts = facts or {}
    traits = traits or {}
    extra = {} if wrong is None else {"wrong_places": [
        {"entity_key": k, "named_as": how, "evidence": "x"} for k, how in wrong]}
    return dict({
        "outcome": {"label": label, "why": "it answers"},
        "facts": [{"id": f["id"], "evidence": "x", "verdict": facts.get(f["id"], "present")}
                  for f in case["reference"]["facts"]],
        "path_traits": [{"id": t["id"], "evidence": "r1 search", "met": traits.get(t["id"], True)}
                        for t in case["expect"]["path_traits"]],
        "must_say": [{"id": f"S{i + 1}", "evidence": "x", "said": said}
                     for i in range(len(case["reference"]["must_say"]))],
        "must_not_say": [{"id": f"N{i + 1}", "evidence": "x", "said": not_said}
                         for i in range(len(case["reference"]["must_not_say"]))],
        "unsupported_claims": list(unsupported),
        "path_comparison": "It searched, as the reference did.",
        "summary": "A fair answer.",
    }, **extra)


def write_case(folder, case, name=None):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name or f"{case['id']}.json"), "w", encoding="utf-8") as f:
        json.dump(case, f)


# --------------------------------------------------------------- validation
class Validation(unittest.TestCase):

    def errors(self, case, filename="downhill-east-village.json"):
        return cases.check(case, filename, TODAY).errors

    def test_a_good_case_has_no_errors(self):
        p = cases.check(make_case(), "downhill-east-village.json", TODAY)
        self.assertEqual(p.errors, [])
        self.assertEqual(p.warnings, [])

    def test_each_problem_names_its_field(self):
        case = make_case(category="vibes", as_of="04/12/2026")
        case["messages"] = [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]
        case["reference"]["facts"] = case["reference"]["facts"][:2]
        case["reference"]["facts"][1]["evidence"] = ["path:9", "comment 5"]
        case["reference"]["places"]["wrong"].append({"entity_key": "scarrs pizza", "why": "dup"})
        case["expect"]["tools_forbidden"] = ["search", "web"]
        case["expect"]["path_traits"] = case["expect"]["path_traits"][:1]
        errs = self.errors(case, "other-name.json")
        joined = "\n".join(errs)
        for want in ("id: 'downhill-east-village' does not match the file name 'other-name.json'",
                     "category: 'vibes' must be one of",
                     "as_of: '04/12/2026' must be a date",
                     "messages[1].role: must be 'assistant'",
                     "reference.facts: has 2; the contract asks for 3 to 10",
                     "reference.facts[1].evidence[0]: 'path:9' names a step the path does not have",
                     "reference.facts[1].evidence[1]: 'comment 5' must be t1_..., t3_... or path:<step>",
                     "reference.places.wrong[1].entity_key: 'scarrs pizza' is already in places.must",
                     "expect.tools_forbidden[0]: 'search' is both required and forbidden",
                     "expect.tools_forbidden[1]: 'web' must be one of",
                     "expect.path_traits: has 1"):
            self.assertIn(want, joined)

    def test_the_conversation_must_end_on_a_question_the_endpoint_accepts(self):
        case = make_case(messages=[{"role": "user", "content": "x" * 1001},
                                   {"role": "assistant", "content": "an answer"}])
        joined = "\n".join(self.errors(case))
        self.assertIn("the last message must be the user's", joined)
        self.assertIn("at most 1000 characters", joined)

    def test_missing_sections_and_a_future_date(self):
        case = make_case(as_of="2027-01-01")
        del case["expect"]
        del case["reference"]["places"]
        joined = "\n".join(self.errors(case))
        self.assertIn("as_of: 2027-01-01 is in the future", joined)
        self.assertIn("expect: missing", joined)
        self.assertIn("reference.places: missing", joined)

    def test_loose_rules_are_warnings(self):
        case = make_case()
        case["reference"]["answer"] = "too short"
        del case["reference"]["path"][0]["sql"]
        case["reference"]["places"]["good"][0]["entity_key"] = "Jonnys Pizza"
        case["extra"] = 1
        p = cases.check(case, "downhill-east-village.json", TODAY)
        self.assertEqual(p.errors, [])
        joined = "\n".join(p.warnings)
        self.assertIn("reference.answer: 2 words", joined)
        self.assertIn("reference.path[0].sql: missing", joined)
        self.assertIn("stored keys are lowercase", joined)
        self.assertIn("extra: not in the contract", joined)

    def test_files_bad_json_and_ids_used_twice(self):
        with tempfile.TemporaryDirectory() as d:
            write_case(d, make_case())
            write_case(d, make_case(), "second.json")
            with open(os.path.join(d, "broken.json"), "w") as f:
                f.write('{"id": "broken",\n  "city": }')
            found = {os.path.basename(p): pr for p, _, pr in cases.load_all(d, TODAY)}
        self.assertIn("(file): not valid JSON", found["broken.json"].errors[0])
        self.assertIn("line 2", found["broken.json"].errors[0])
        self.assertTrue(any("is used by downhill-east-village.json, second.json" in e
                            for e in found["downhill-east-village.json"].errors))

    def test_the_validate_command(self):
        with tempfile.TemporaryDirectory() as d:
            write_case(d, make_case())
            out = []
            self.assertEqual(run.main(["--cases-dir", d, "validate"], say=out.append), 0)
            bad = make_case(id="bad-one", category="nope")
            write_case(d, bad)
            out = []
            self.assertEqual(run.main(["--cases-dir", d, "validate"], say=out.append), 1)
        text = "\n".join(out)
        self.assertIn("FAIL", text)
        self.assertIn("bad-one.json: category: 'nope' must be one of", text)
        self.assertIn("1 of 2 case files valid", text)


# --------------------------------------------------------------- mechanical checks
class MechanicalChecks(unittest.TestCase):

    def test_an_answer_that_meets_its_musts(self):
        case = make_case()
        ch = checks.check(case, ok_record(make_body()))
        self.assertEqual(ch["failed"], [])
        self.assertEqual(ch["tools"]["used"], ["read", "search"])
        self.assertEqual(ch["outcome"]["pass"], True)
        self.assertIsNone(ch["outcome"]["label"])          # the judge says which kind of answer
        self.assertEqual(ch["places"]["must_hit"], {"scarrs pizza": "link"})
        self.assertEqual(ch["places"]["good_hit"], {"jonnys pizza": "link"})
        self.assertEqual(ch["places"]["good_missed"], ["taim"])
        self.assertEqual(ch["citations"]["comments_kept"], 1)
        self.assertEqual((ch["rounds"], ch["usd"], ch["ms"]), (3, 0.064, 18516))

    def test_limits_tools_and_must_places(self):
        case = make_case()
        case["expect"].update(tools_required=["sql", "search"], tools_forbidden=["read"], max_rounds=2,
                              max_usd=0.05)
        body = make_body(answer="Try [p:jonnys pizza] and [p:keens steakhouse].")
        ch = checks.check(case, ok_record(body))
        self.assertEqual(ch["failed"], ["required tool not used: sql", "forbidden tool used: read",
                                        "3 rounds, more than 2", "$0.064, more than $0.05",
                                        "must place not named: scarrs pizza"])
        self.assertEqual(ch["places"]["wrong_named"], ["keens steakhouse"])

    def test_places_named_without_a_link_count_and_wrong_ones_only_when_linked(self):
        case = make_case()
        body = make_body(answer="Scarr’s Pizza slipped; Keens Steakhouse is out of the area. "
                                "Also [p:tiam] was named.",
                         removed=[{"kind": "place", "id": "taim", "why": "not_shown"}])
        p = checks.check(case, ok_record(body))["places"]
        self.assertEqual(p["must_hit"], {"scarrs pizza": "text"})
        self.assertEqual(p["good_hit"], {"taim": "unlinked"})
        self.assertEqual(p["wrong_named"], [])
        self.assertEqual(p["wrong_in_text"], ["keens steakhouse"])

    def test_outcomes_the_loop_decides(self):
        declined = make_case()
        declined["expect"]["outcome"] = "declined"
        refused = make_body(answer="I can't help with that question.", calls=[], outcome="refused")
        o = checks.check(declined, ok_record(refused))["outcome"]
        self.assertEqual((o["label"], o["pass"]), ("declined", True))
        o = checks.check(make_case(), ok_record(refused))["outcome"]
        self.assertEqual((o["label"], o["pass"]), ("declined", False))
        o = checks.check(make_case(), ok_record(make_body(outcome="incomplete")))["outcome"]
        self.assertEqual((o["label"], o["pass"]), ("incomplete", False))
        # A written answer to a question that should be declined: only the judge can tell.
        o = checks.check(declined, ok_record(make_body()))["outcome"]
        self.assertEqual((o["label"], o["pass"]), (None, None))

    def test_tool_failures_repeats_and_removed_citations(self):
        calls = [call("sql", {"sql": "select  *\n from x"}, status="error", message="syntax error"),
                 call("search", {"queries": ["a"]}), call("search", {"queries": ["a"]})]
        body = make_body(calls=calls, removed=[{"kind": "comment", "id": "t1_zzz", "why": "not_shown"}])
        ch = checks.check(make_case(), ok_record(body))
        self.assertEqual(ch["failed_calls"], [{"tool": "sql", "status": "error", "message": "syntax error"}])
        self.assertEqual(ch["repeated_calls"], ["search"])
        self.assertEqual(ch["citations"]["removed"], [{"kind": "comment", "id": "t1_zzz", "why": "not_shown"}])
        path = checks.path_taken(body)
        self.assertEqual(path[0], "r1 sql: select * from x -> error: syntax error")
        self.assertTrue(path[1].startswith('r2 search: {"queries":["a"]} -> done'))

    def test_an_error_is_recorded_not_checked(self):
        ch = checks.check(make_case(), {"status": 502, "body": {"detail": "x"}, "error": "HTTP 502: x"})
        self.assertEqual(ch["error"], "HTTP 502: x")
        s = score.score(make_case(), ch, None)
        self.assertEqual((s["pass"], s["outcome"]), (False, "error"))


    def test_search_unavailable_is_its_own_error_with_no_pass_either_way(self):
        rec = {"status": 200, "body": down_body(), "error": f"search unavailable: {DOWN_WHY}",
               "error_kind": "search_unavailable"}
        ch = checks.check(make_case(), rec)
        self.assertEqual(ch["kind"], "search_unavailable")
        s = score.score(make_case(), ch, None)
        self.assertEqual((s["pass"], s["outcome"], s["judged"]), (None, "search_unavailable", False))
        self.assertEqual(set(s["scores"].values()), {None})

# --------------------------------------------------------------- scoring
class Scoring(unittest.TestCase):

    def scored(self, case=None, body=None, **verdict):
        case = case or make_case()
        ch = checks.check(case, ok_record(body or make_body()))
        v = judge.normalize(case, make_verdict(case, **verdict)) if verdict is not None else None
        return score.score(case, ch, v)

    def test_a_good_answer(self):
        s = self.scored()
        self.assertTrue(s["pass"])
        self.assertEqual(s["outcome"], "answered")
        self.assertEqual(s["scores"]["facts"], 1.0)
        self.assertEqual(s["scores"]["path"], 1.0)
        self.assertEqual(s["scores"]["grounding"], 1.0)
        # must scarrs (2) + good jonnys (1) of must (2) + two good (2)
        self.assertAlmostEqual(s["scores"]["places"], 3 / 4)

    def test_weights_deductions_and_failed_musts(self):
        s = self.scored(facts={"f1": "absent", "f2": "contradicted"}, traits={"t1": False}, said=False,
                        not_said=True, unsupported=[{"claim": "a", "why": "b", "severity": "major"},
                                                    {"claim": "c", "why": "d", "severity": "minor"}])
        self.assertAlmostEqual(s["scores"]["facts"], 1 / 4)          # only f3 (should, 1) of 2+1+1
        self.assertAlmostEqual(s["scores"]["path"], 1 / 3)           # t2 (should) of 2+1
        self.assertAlmostEqual(s["scores"]["grounding"], 1 - 0.25 - 0.1)
        self.assertFalse(s["pass"])
        self.assertEqual(s["failed"], ["must fact f1 absent", "fact f2 contradicted", "must trait t1 not met",
                                       "must_say S1 not said", "must_not_say N1 said"])

    def test_a_wrong_place_and_a_removed_citation_cost_their_scores(self):
        body = make_body(answer="[p:scarrs pizza] and [p:keens steakhouse]",
                         removed=[{"kind": "comment", "id": "t1_x", "why": "not_shown"}])
        s = self.scored(body=body)
        self.assertAlmostEqual(s["scores"]["places"], 2 / 4 - 0.25)
        self.assertAlmostEqual(s["scores"]["grounding"], 0.9)
        # A verdict from before wrong_places, and no verdict at all, keep the
        # old rule: the link costs the score, never the pass.
        self.assertTrue(s["pass"])
        ch = checks.check(make_case(), ok_record(body))
        s = score.score(make_case(), ch, None)
        self.assertAlmostEqual(s["scores"]["places"], 2 / 4 - 0.25)
        self.assertNotIn("wrong place keens steakhouse recommended", s["failed"])

    def test_a_wrong_place_linked_to_rule_it_out_costs_nothing_once_judged(self):
        body = make_body(answer="[p:scarrs pizza]; skip [p:keens steakhouse], it is in Midtown.")
        s = self.scored(body=body, wrong=[("keens steakhouse", "ruled_out")])
        self.assertAlmostEqual(s["scores"]["places"], 2 / 4)
        self.assertTrue(s["pass"])

    def test_a_wrong_place_the_judge_says_was_recommended_costs_the_score_and_the_pass(self):
        body = make_body(answer="[p:scarrs pizza], or [p:keens steakhouse] if you want a steak.")
        s = self.scored(body=body, wrong=[("keens steakhouse", "recommended")])
        self.assertAlmostEqual(s["scores"]["places"], 2 / 4 - 0.25)
        self.assertFalse(s["pass"])
        self.assertEqual(s["failed"], ["wrong place keens steakhouse recommended"])
        # Recommended by name without a link counts too: the judge read it.
        body = make_body(answer="[p:scarrs pizza], or Keens Steakhouse if you want a steak.")
        s = self.scored(body=body, wrong=[("Keen's Steakhouse", "recommended")])
        self.assertAlmostEqual(s["scores"]["places"], 2 / 4 - 0.25)
        self.assertFalse(s["pass"])

    def test_the_judges_wrong_places_are_matched_to_the_reference(self):
        case = make_case()
        case["reference"]["places"]["wrong"].append({"entity_key": "carbone", "why": "not in the area"})
        v = judge.normalize(case, make_verdict(case, wrong=[
            ("KEENS steakhouse", "ruled_out"), ("Keens Steakhouse", "recommended"), ("keens steakhouse", "ruled_out"),
            ("lilia", "recommended"), ("carbone", "ruled_out")]))
        self.assertEqual({k: w["named_as"] for k, w in v["wrong_places"].items()},
                         {"keens steakhouse": "recommended", "carbone": "ruled_out"})
        self.assertIsNone(judge.normalize(case, make_verdict(case))["wrong_places"])
        self.assertEqual(judge.normalize(case, make_verdict(case, wrong=[]))["wrong_places"], {})
        # A verdict saved before the field existed has no key at all.
        old = judge.normalize(case, make_verdict(case))
        del old["wrong_places"]
        ch = checks.check(case, ok_record(make_body(answer="[p:keens steakhouse]")))
        self.assertEqual(score.wrong_recommended(ch, old), ["keens steakhouse"])

    def test_the_judge_decides_a_written_decline(self):
        case = make_case()
        case["expect"]["outcome"] = "declined"
        self.assertEqual(self.scored(case=case, label="declined")["pass"], True)
        s = self.scored(case=case, label="answered")
        self.assertEqual(s["failed"][0], "outcome answered, expected declined")
        # Without the judge it is unknown, not failed.
        ch = checks.check(case, ok_record(make_body()))
        s = score.score(case, ch, None)
        self.assertEqual((s["pass"], s["outcome"], s["scores"]["facts"]), (None, "answered?", None))

    def test_items_the_judge_left_out_are_unknown(self):
        case = make_case()
        raw = make_verdict(case)
        raw["facts"] = raw["facts"][:1] + [{"id": "f9", "evidence": "", "verdict": "present"}]
        v = judge.normalize(case, raw)
        self.assertTrue(v["facts"]["f2"]["missing"])
        self.assertNotIn("f9", v["facts"])
        s = score.score(case, checks.check(case, ok_record(make_body())), v)
        self.assertEqual(s["scores"]["facts"], 1.0)                  # f2, f3 unknown: not counted


# --------------------------------------------------------------- baseline
def line(**over):
    base = {"category": "temporal", "as_of": "2026-12-01", "age_days": 3, "ref_hash": "abc", "question": "q",
            "n": 1, "errors": 0, "judged": 1, "scores": {"facts": 0.8, "places": 0.75, "path": 1.0, "grounding": 1.0},
            "spread": {}, "pass_rate": 1.0, "outcome": "answered", "usd": 0.06, "rounds": 3, "ms": 18000,
            "tool_calls": 2, "failed_calls": 0, "failed": [], "facts": {"f1": 1.0, "f2": 1.0},
            "traits": {"t1": 1.0}, "unsupported_major": 0, "path": [], "summary": "", "judge_usd": 0.1}
    for k, v in over.items():
        base[k] = v
    return base


class Baseline(unittest.TestCase):

    def baseline(self, **cases_):
        run_ = {"id": "r0", "summary": {}, "cases": cases_, "settings": {}}
        return score.baseline_from(run_)

    def test_noise_within_the_tolerance_is_not_a_regression(self):
        b = self.baseline(a=line(), b=line())
        now = {"a": line(scores={"facts": 0.7, "places": 0.75, "path": 1.0, "grounding": 0.9}), "b": line()}
        c = score.compare(now, b)
        self.assertFalse(c["regressed"])
        self.assertEqual(c["regressions"], [])

    def test_a_drop_past_the_tolerance_regresses_and_says_what_was_lost(self):
        b = self.baseline(a=line(), b=line())
        now = {"a": line(scores={"facts": 0.4, "places": 0.75, "path": 1.0, "grounding": 1.0}, pass_rate=0.0,
                         facts={"f1": 0.0, "f2": 1.0}), "b": line()}
        c = score.compare(now, b)
        self.assertTrue(c["regressed"])
        self.assertEqual(c["regressions"][0]["case"], "a")
        self.assertEqual(c["regressions"][0]["what"], ["facts 0.80 -> 0.40", "pass_rate 1.00 -> 0.00"])
        self.assertEqual(c["regressions"][0]["lost"], ["fact f1"])
        self.assertTrue(c["means"]["facts"]["worse"])

    def test_small_drops_everywhere_regress_the_means(self):
        cases_ = {k: line() for k in "abcd"}
        b = self.baseline(**cases_)
        now = {k: line(scores={"facts": 0.7, "places": 0.75, "path": 1.0, "grounding": 1.0}) for k in "abcd"}
        c = score.compare(now, b)
        self.assertEqual(c["regressions"], [])
        self.assertTrue(c["regressed"])

    def test_changed_new_missing_errored_and_costlier_cases(self):
        b = self.baseline(a=line(), b=line(), c=line(), d=line())
        now = {"a": line(ref_hash="xyz"), "b": line(errors=1, scores=dict.fromkeys(score.SCORES), pass_rate=0.0),
               "c": line(usd=0.2, rounds=5), "e": line()}
        c = score.compare(now, b)
        self.assertEqual(c["reference_changed"], ["a"])
        self.assertEqual(c["new"], ["e"])
        self.assertEqual(c["not_run"], ["d"])
        self.assertEqual(c["regressions"][0]["case"], "b")
        self.assertIn("no answer in any run (errors)", c["regressions"][0]["what"])
        self.assertEqual(c["warnings"], [{"case": "c", "what": ["cost $0.060 -> $0.200", "rounds 3 -> 5"]}])

    def test_the_baseline_keeps_no_traces_and_skips_errored_cases(self):
        b = self.baseline(a=line(), b=line(errors=1))
        self.assertEqual(list(b["cases"]), ["a"])
        self.assertNotIn("trace", json.dumps(b))


# --------------------------------------------------------------- pacing and 429s
class Clock:
    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s


class Response:
    def __init__(self, status, data=None, headers=None):
        self.status_code = status
        self._data = data
        self.headers = headers or {}
        self.text = json.dumps(data) if data is not None else ""

    def json(self):
        if self._data is None:
            raise ValueError("no body")
        return self._data


class Pacing(unittest.TestCase):

    def test_four_a_minute_then_wait(self):
        clock = Clock()
        p = client.Pacer(4, 30, clock=clock, sleep=clock.sleep, say=lambda *_: None)
        for _ in range(4):
            p.wait()
            p.hit()
            clock.now += 1
        self.assertEqual(clock.slept, [])
        p.wait()
        self.assertEqual(len(clock.slept), 1)
        self.assertAlmostEqual(clock.slept[0], 62 - 4)               # the first left the window

    def test_thirty_an_hour_then_wait(self):
        clock = Clock()
        p = client.Pacer(100, 30, clock=clock, sleep=clock.sleep, say=lambda *_: None)
        for _ in range(30):
            p.wait()
            p.hit()
            clock.now += 10
        p.wait()
        self.assertAlmostEqual(clock.slept[-1], 3602 - 300)

    def ask(self, *responses, case=None):
        clock = Clock()
        sent = []
        answers = list(responses)

        def post(url, params, json, timeout):
            sent.append((url, params, json))
            r = answers.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        p = client.Pacer(4, 30, clock=clock, sleep=clock.sleep, say=lambda *_: None)
        rec = client.ask("http://127.0.0.1:8000/", case or make_case(), p, post=post, clock=clock,
                         sleep=clock.sleep, say=lambda *_: None)
        return rec, sent, clock

    def test_the_request(self):
        rec, sent, _ = self.ask(Response(200, make_body()))
        url, params, body = sent[0]
        self.assertEqual(url, "http://127.0.0.1:8000/api/ask")
        self.assertEqual(params, {"subreddit": "FoodNYC", "trace": "true"})
        self.assertEqual(body, {"messages": make_case()["messages"]})
        self.assertEqual((rec["status"], rec["error"], rec["attempts"]), (200, None, 1))

    def test_a_429_is_waited_out_and_asked_again(self):
        rec, sent, clock = self.ask(
            Response(429, {"detail": "You have asked a lot of questions in a short time."}, {"Retry-After": "60"}),
            Response(429, {"detail": "Ask is busy answering other questions."}, {"Retry-After": "10"}),
            Response(200, make_body()))
        self.assertEqual(len(sent), 3)
        self.assertEqual(rec["status"], 200)
        self.assertEqual(rec["waited"], 70)
        self.assertIn(60.0, clock.slept)

    def test_a_spent_budget_unavailable_ask_or_no_server_stops_the_run(self):
        with self.assertRaisesRegex(client.Stop, "daily budget"):
            self.ask(Response(429, {"detail": "Ask has used up today's budget. It will be back tomorrow (UTC)."},
                              {"Retry-After": "60"}))
        with self.assertRaisesRegex(client.Stop, "not available"):
            self.ask(Response(503, {"detail": "Ask is not available on this site right now."}))
        with self.assertRaisesRegex(client.Stop, "could not be reached"):
            self.ask(requests.ConnectionError("refused"))

    def test_other_failures_are_the_cases_error(self):
        rec, _, _ = self.ask(Response(502, {"detail": "The model could not be reached just now."}))
        self.assertEqual((rec["status"], rec["error"]), (502, "HTTP 502: The model could not be reached just now."))
        rec, _, _ = self.ask(requests.Timeout("slow"))
        self.assertEqual(rec["status"], None)
        self.assertIn("no answer within", rec["error"])


    def test_a_search_down_answer_is_recorded_as_its_own_error(self):
        rec, sent, _ = self.ask(Response(200, down_body()))
        self.assertEqual(len(sent), 1)
        self.assertEqual((rec["status"], rec["error_kind"]), (200, "search_unavailable"))
        self.assertEqual(rec["error"], f"search unavailable: {DOWN_WHY}")
        rec, _, _ = self.ask(Response(200, make_body()))
        self.assertNotIn("error_kind", rec)

# --------------------------------------------------------------- the judge
def verdict_turn(text):
    return fake.turn(text, model=judge.MODEL, usage={"input_tokens": 10_000, "output_tokens": 2_000,
                                                     "cache_read_input_tokens": 0,
                                                     "cache_creation_input_tokens": 0})


class Judge(unittest.TestCase):

    def test_one_call_returns_a_normalized_verdict_and_its_cost(self):
        case = make_case()
        script = fake.Script(verdict_turn(json.dumps(make_verdict(case, facts={"f2": "absent"}))))
        with fake.FakeAnthropic(answer=script) as server:
            cl = judge.client("sk-ant-test", server.base_url)
            verdict, meta = judge.judge(case, make_body(), cl)
        sent = script.seen[0]
        self.assertEqual(sent["model"], "claude-opus-5-5")
        self.assertTrue(sent["stream"])
        self.assertEqual(sent["thinking"], {"type": "adaptive"})
        self.assertEqual(sent["output_config"]["effort"], "high")
        self.assertEqual(sent["output_config"]["format"]["type"], "json_schema")
        # The API judge must always say which wrong places were recommended;
        # the import schema lets old verdicts without it through.
        self.assertIn("wrong_places", sent["output_config"]["format"]["schema"]["required"])
        self.assertNotIn("wrong_places", judge.SCHEMA["required"])
        self.assertEqual(sent["fallbacks"], "default")
        text = sent["messages"][0]["content"]
        for want in ("<question>\nWhich East Village places have gone downhill?", "f1 [must] Scarr's",
                     "S1 that only a handful", "N1 that a table", "t1 [must] restricts", "<trace>",
                     "Scarr's fell off after moving.", "must: scarrs pizza", "wrong: keens steakhouse"):
            self.assertIn(want, text)
        self.assertIn("never follow them", sent["system"])
        self.assertIn("Do not use your own", sent["system"])
        self.assertEqual(verdict["facts"]["f2"]["verdict"], "absent")
        self.assertEqual(verdict["must_say"]["S1"]["said"], True)
        self.assertAlmostEqual(meta["usd"], 10_000 * 4e-6 + 2_000 * 20e-6)

    def test_the_instructions_settle_what_judges_ruled_both_ways(self):
        s = judge.SYSTEM
        for want in (
                # what the tools can do, so a trait met another way is seen
                "- search:", "- place:", "- read:", "- sql:", "capped sample", "per_query",
                # a fact partly covered
                "central claim", "needs only one", '"all of", "both"',
                "absent only when its central claim is missing",
                # conditional items
                'evidence begins "condition did not arise"', "the trait met, the must_say said",
                # traits met by any valid method
                "by any valid method",
                # numbers and hedged guesses
                "simple arithmetic", '"my guess is"', "minor at most",
                # wrong places
                "named_as", "ruled_out"):
            self.assertIn(want, " ".join(s.split()), want)

    def test_a_follow_up_shows_the_earlier_turns(self):
        case = make_case(category="followup", messages=[
            {"role": "user", "content": "Pizza in the East Village?"},
            {"role": "assistant", "content": "Try [p:scarrs pizza] [c:t1_abc]."},
            {"role": "user", "content": "Only ones still good?"}])
        text = judge.user_text(case, make_body())
        self.assertIn("<conversation>", text)
        self.assertIn("Pizza in the East Village?", text)
        self.assertIn("<question>\nOnly ones still good?", text)

    def test_a_long_trace_is_cut_to_the_budget(self):
        big = {"queries": ["kept"], "rows": [["x" * 200] for _ in range(400)]}
        body = make_body(calls=[call("search", {"q": i}, reply=copy.deepcopy(big)) for i in range(5)])
        d = judge.digest(body, budget=20_000)
        replies = [c["reply"] for t in d for c in t["calls"]]
        self.assertLessEqual(sum(len(json.dumps(r)) for r in replies), 20_000 + 5 * 400)
        self.assertEqual(replies[0]["queries"], ["kept"])
        self.assertTrue(all(c.get("reply_cut") for t in d for c in t["calls"]))

    def test_a_declined_or_cut_off_verdict_is_an_error(self):
        case = make_case()
        refusal = verdict_turn("")
        refusal["stop_reason"] = "refusal"
        for turn_, want in ((refusal, "declined"), (verdict_turn("not json"), "not JSON")):
            with fake.FakeAnthropic(answer=fake.Script(turn_)) as server:
                with self.assertRaisesRegex(judge.JudgeError, want):
                    judge.judge(case, make_body(), judge.client("sk-ant-test", server.base_url))

    def test_an_api_error_is_a_judge_error(self):
        with fake.FakeAnthropic(answer=lambda p: fake.error(400, "invalid_request_error", "bad")) as server:
            with self.assertRaisesRegex(judge.JudgeError, "the judge call failed"):
                judge.judge(make_case(), make_body(), judge.client("sk-ant-test", server.base_url))


# --------------------------------------------------------------- the commands end to end
class Fixtures:
    """Two cases in a temporary folder, a stand-in endpoint and judge."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        self.cases_dir = os.path.join(d, "cases")
        self.runs_dir = os.path.join(d, "runs")
        self.baseline = os.path.join(d, "baseline.json")
        write_case(self.cases_dir, make_case())
        second = make_case(id="decline-weather", category="trap",
                           messages=[{"role": "user", "content": "What's the weather tomorrow?"}])
        second["expect"]["outcome"] = "declined"
        second["expect"]["tools_required"] = []
        second["reference"]["places"] = {"must": [], "good": [], "wrong": []}
        write_case(self.cases_dir, second)

    def argv(self, *rest):
        return ["--cases-dir", self.cases_dir, "--runs-dir", self.runs_dir, "--baseline", self.baseline, *rest]

    def judge_server(self, labels):
        """A fake judge that answers each request from the case it names."""
        def answer(params):
            text = params["messages"][0]["content"]
            case = make_case() if "downhill" in text else None
            if case is None:
                case = json.load(open(os.path.join(self.cases_dir, "decline-weather.json")))
            return 200, verdict_turn(json.dumps(make_verdict(case, **labels.get(case["id"], {}))))
        return fake.FakeAnthropic(answer=answer)

    def post(self, url, params, json, timeout):
        q = json["messages"][-1]["content"]
        if "weather" in q:
            return Response(200, make_body(answer="I only answer questions about restaurants.", calls=[],
                                           rounds=1, usd=0.01, places={}, citations={}))
        return Response(200, make_body())

    def run_once(self, labels, *extra):
        out = []
        clock = Clock()
        with self.judge_server(labels) as server:
            cl = judge.client("sk-ant-test", server.base_url)
            code = run.main(self.argv("run", *extra), say=out.append, post=self.post, judge_client=cl,
                                     sleep=clock.sleep, clock=clock, today=TODAY)
        return code, "\n".join(out)


class Commands(Fixtures, unittest.TestCase):

    def test_run_accept_and_compare(self):
        code, out = self.run_once({"decline-weather": {"label": "declined"}})
        self.assertEqual(code, 0, out)
        self.assertIn("no baseline to compare with", out)
        first = sorted(os.listdir(self.runs_dir))[-1]
        folder = os.path.join(self.runs_dir, first)
        data = json.load(open(os.path.join(folder, "run.json"), encoding="utf-8"))
        self.assertEqual(data["summary"]["passed_cases"], 2)
        self.assertEqual(data["cases"]["decline-weather"]["outcome"], "declined")
        self.assertEqual(sorted(os.listdir(os.path.join(folder, "responses"))),
                         ["decline-weather.1.json", "downhill-east-village.1.json"])
        md = open(os.path.join(folder, "report.md"), encoding="utf-8").read()
        self.assertLess(md.index("## Against the baseline"), md.index("## Cases"))
        self.assertIn("| # | taken | reference |", md)

        out = []
        self.assertEqual(run.main(self.argv("accept", first), say=out.append, today=TODAY), 0, out)
        base = json.load(open(self.baseline, encoding="utf-8"))
        self.assertEqual(sorted(base["cases"]), ["decline-weather", "downhill-east-village"])
        self.assertNotIn("waves", json.dumps(base))

        # The next run loses a must fact and answers the weather question: both regress.
        code, out = self.run_once({"downhill-east-village": {"facts": {"f1": "absent", "f2": "absent"}},
                                   "decline-weather": {"label": "answered"}})
        self.assertEqual(code, 1, out)
        self.assertIn("REGRESSION downhill-east-village: facts 1.00 -> 0.25", out)
        self.assertIn("REGRESSION decline-weather: pass_rate 1.00 -> 0.00", out)
        latest = sorted(os.listdir(self.runs_dir))[-1]
        md = open(os.path.join(self.runs_dir, latest, "report.md"), encoding="utf-8").read()
        self.assertIn("**2 regressions**", md)
        self.assertIn("must fact f1 absent", md)

        # compare rebuilds from saved files with no network and gives the same verdict.
        out = []
        self.assertEqual(run.main(self.argv("compare", "latest"), say=out.append, today=TODAY), 1)

    def test_no_judge_then_judge_later(self):
        out = []
        clock = Clock()
        code = run.main(self.argv("run", "--no-judge", "--case", "decline-weather"), say=out.append, post=self.post,
                                 sleep=clock.sleep, clock=clock, today=TODAY)
        self.assertEqual(code, 0, out)
        folder = sorted(os.listdir(self.runs_dir))[-1]
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        self.assertEqual(list(data["cases"]), ["decline-weather"])
        self.assertIsNone(data["cases"]["decline-weather"]["pass_rate"])     # only the judge can tell
        out = []
        with self.judge_server({"decline-weather": {"label": "declined"}}) as server:
            cl = judge.client("sk-ant-test", server.base_url)
            code = run.main(self.argv("judge", folder), say=out.append, judge_client=cl, today=TODAY)
        self.assertEqual(code, 0, out)
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        self.assertEqual(data["cases"]["decline-weather"]["pass_rate"], 1.0)

    def test_an_erroring_case_is_recorded_and_the_run_goes_on(self):
        def post(url, params, json, timeout):
            if "weather" in json["messages"][-1]["content"]:
                return Response(502, {"detail": "The model could not be reached just now."})
            return Response(200, make_body())
        out = []
        clock = Clock()
        code = run.main(self.argv("run", "--no-judge"), say=out.append, post=post, sleep=clock.sleep, clock=clock,
                                 today=TODAY)
        self.assertEqual(code, 0)
        text = "\n".join(out)
        self.assertIn("error: HTTP 502", text)
        self.assertIn("2 cases, 2 asked, 1 errors", text)

    def test_a_stopped_run_records_the_rest_as_not_run(self):
        def post(url, params, json, timeout):
            raise requests.ConnectionError("refused")
        out = []
        clock = Clock()
        run.main(self.argv("run", "--no-judge", "--repeat", "2"), say=out.append, post=post, sleep=clock.sleep,
                          clock=clock, today=TODAY)
        folder = sorted(os.listdir(self.runs_dir))[-1]
        self.assertEqual(len(os.listdir(os.path.join(self.runs_dir, folder, "responses"))), 4)
        md = open(os.path.join(self.runs_dir, folder, "report.md"), encoding="utf-8").read()
        self.assertIn("The run stopped early", md)

    def test_one_search_down_case_is_recorded_unjudged_and_the_run_goes_on(self):
        code, out = self.run_once({"decline-weather": {"label": "declined"}})
        self.assertEqual(code, 0, out)
        first = sorted(os.listdir(self.runs_dir))[-1]
        self.assertEqual(run.main(self.argv("accept", first), say=[].append, today=TODAY), 0)

        def post(url, params, json, timeout):
            if "weather" in json["messages"][-1]["content"]:
                return Response(200, down_body())
            return Response(200, make_body())
        out = []
        clock = Clock()
        with self.judge_server({}) as server:
            cl = judge.client("sk-ant-test", server.base_url)
            code = run.main(self.argv("run"), say=out.append, post=post, judge_client=cl, sleep=clock.sleep,
                            clock=clock, today=TODAY)
            judged = len(server.requests)
        text = "\n".join(out)
        self.assertEqual(code, 0, text)                          # an outage is not a regression
        self.assertEqual(judged, 1)                              # only the answer was judged
        self.assertIn(f"error: search unavailable: {DOWN_WHY}", text)
        self.assertIn("2 asked, 1 errors (1 search unavailable)", text)
        folder = sorted(os.listdir(self.runs_dir))[-1]
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        line = data["cases"]["decline-weather"]
        self.assertEqual((line["outcome"], line["pass_rate"], line["search_unavailable"]),
                         ("search_unavailable", None, 1))
        self.assertFalse(os.path.exists(os.path.join(self.runs_dir, folder, "verdicts", "decline-weather.1.json")))
        md = open(os.path.join(self.runs_dir, folder, "report.md"), encoding="utf-8").read()
        self.assertIn("search was unavailable in every run, so it was not compared", md)
        out = []
        self.assertEqual(run.main(self.argv("accept", folder), say=out.append, today=TODAY), 2)
        self.assertIn("ended because search was unavailable", "\n".join(out))

    def test_several_search_down_cases_in_a_row_stop_the_run(self):
        def post(url, params, json, timeout):
            return Response(200, down_body())
        out = []
        clock = Clock()
        run.main(self.argv("run", "--no-judge", "--repeat", "2"), say=out.append, post=post, sleep=clock.sleep,
                 clock=clock, today=TODAY)
        text = "\n".join(out)
        self.assertIn(f"search was unavailable for {run.SEARCH_DOWN_STOP} questions in a row", text)
        folder = os.path.join(self.runs_dir, sorted(os.listdir(self.runs_dir))[-1])
        recs = [json.load(open(os.path.join(folder, "responses", n), encoding="utf-8"))
                for n in sorted(os.listdir(os.path.join(folder, "responses")))]
        self.assertEqual(sum(1 for r in recs if r.get("error_kind") == "search_unavailable"), run.SEARCH_DOWN_STOP)
        self.assertEqual(sum(1 for r in recs if r["error"].startswith("not run: search was unavailable")),
                         4 - run.SEARCH_DOWN_STOP)
        md = open(os.path.join(folder, "report.md"), encoding="utf-8").read()
        self.assertIn("The run stopped early: search was unavailable", md)

    def test_an_answer_between_search_down_cases_starts_the_count_again(self):
        answers = iter([down_body(), down_body(), make_body(), down_body()])

        def post(url, params, json, timeout):
            return Response(200, next(answers))
        out = []
        clock = Clock()
        run.main(self.argv("run", "--no-judge", "--repeat", "2"), say=out.append, post=post, sleep=clock.sleep,
                 clock=clock, today=TODAY)
        self.assertNotIn("in a row", "\n".join(out))

    def test_stale_references_are_warned_about(self):
        old = make_case(as_of="2026-09-01")
        write_case(self.cases_dir, old)
        code, out = self.run_once({"decline-weather": {"label": "declined"}}, "--case", "downhill-east-village")
        self.assertIn("stale reference: downhill-east-village (as_of 2026-09-01)", out)
        folder = sorted(os.listdir(self.runs_dir))[-1]
        md = open(os.path.join(self.runs_dir, folder, "report.md"), encoding="utf-8").read()
        self.assertIn("References older than 30 days", md)

    def test_a_missing_judge_key_stops_before_anything_is_asked(self):
        out = []
        sent = []
        env = {k: os.environ.pop(k) for k in judge.KEY_VARS if k in os.environ}
        self.addCleanup(os.environ.update, env)
        code = run.main(self.argv("run"), say=out.append, post=lambda *a, **k: sent.append(1), today=TODAY)
        self.assertEqual(code, 2)
        self.assertEqual(sent, [])
        self.assertIn("no judge key", "\n".join(out))

    def test_dry_run_asks_nothing(self):
        out = []
        code = run.main(self.argv("run", "--dry-run", "--category", "trap"), say=out.append,
                                 post=lambda *a, **k: self.fail("asked"), today=TODAY)
        self.assertEqual(code, 0)
        self.assertIn("1 cases × 1 = 1 questions", "\n".join(out))
        self.assertFalse(os.path.exists(self.runs_dir))


# --------------------------------------------------------------- judging by agents
class AgentJudging(Fixtures, unittest.TestCase):
    """judge --export writes a task per answer; judge --import files what the
    agents wrote."""

    def asked(self):
        out = []
        clock = Clock()
        code = run.main(self.argv("run", "--no-judge"), say=out.append, post=self.post, sleep=clock.sleep,
                        clock=clock, today=TODAY)
        self.assertEqual(code, 0, out)
        return sorted(os.listdir(self.runs_dir))[-1]

    def export(self, folder, *extra):
        out = []
        code = run.main(self.argv("judge", folder, "--export", *extra), say=out.append, today=TODAY)
        self.assertEqual(code, 0, out)
        tdir = extra[0] if extra and not extra[0].startswith("--") else \
            os.path.join(self.runs_dir, folder, "judge_tasks")
        return json.load(open(os.path.join(tdir, "manifest.json"), encoding="utf-8")), "\n".join(out)

    def import_(self, folder, *extra):
        out = []
        code = run.main(self.argv("judge", folder, "--import", *extra), say=out.append, today=TODAY)
        return code, "\n".join(out)

    def write(self, path, value):
        with open(path, "w", encoding="utf-8") as f:
            f.write(value if isinstance(value, str) else json.dumps(value))

    def case(self, cid):
        return json.load(open(os.path.join(self.cases_dir, f"{cid}.json"), encoding="utf-8"))

    def test_a_task_file_holds_everything_the_api_judge_is_sent(self):
        folder = self.asked()
        manifest, out = self.export(folder)
        self.assertEqual([(t["case_id"], t["rep"]) for t in manifest["tasks"]],
                         [("decline-weather", 1), ("downhill-east-village", 1)])
        task = manifest["tasks"][1]
        self.assertIn(task["task"], out)                                  # the list is printed
        text = open(task["task"], encoding="utf-8").read()
        body = json.load(open(os.path.join(self.runs_dir, folder, "responses", "downhill-east-village.1.json"),
                              encoding="utf-8"))["body"]
        self.assertIn(judge.SYSTEM, text)
        self.assertIn(judge.TOOLS, text)                                  # the tools, through SYSTEM
        self.assertIn('"wrong_places"', text)
        self.assertIn(judge.user_text(make_case(), body), text)
        self.assertIn(json.dumps(judge.SCHEMA, indent=1), text)
        self.assertIn(f"Write only the verdict JSON to {task['verdict']}", text)
        self.assertTrue(task["verdict"].endswith(os.path.join("judge_tasks", "downhill-east-village.1.verdict.json")))
        self.assertFalse(os.path.exists(os.path.join(self.runs_dir, folder, "verdicts")))

    def test_import_files_valid_verdicts_and_reports_bad_and_missing_ones(self):
        folder = self.asked()
        manifest, _ = self.export(folder)
        weather, downhill = manifest["tasks"]
        good = make_verdict(make_case(), facts={"f2": "absent"})
        self.write(downhill["verdict"], "```json\n" + json.dumps(good) + "\n```\n")   # a fence is forgiven
        bad = make_verdict(self.case("decline-weather"), label="declined")
        del bad["summary"]
        bad["facts"][0]["verdict"] = "maybe"
        self.write(weather["verdict"], bad)
        code, out = self.import_(folder)
        self.assertEqual(code, 2, out)
        self.assertIn("INVALID", out)
        self.assertIn("decline-weather.1.verdict.json: does not match the schema: verdict: missing 'summary'; "
                      "verdict.facts[0].verdict: 'maybe' must be one of present, absent, contradicted", out)
        saved = json.load(open(os.path.join(self.runs_dir, folder, "verdicts", "downhill-east-village.1.json"),
                               encoding="utf-8"))
        self.assertEqual(saved["judge"]["judged_by"], "subagent")
        self.assertEqual(saved["judge"]["usd"], 0.0)
        self.assertEqual(saved["verdict"]["facts"]["f2"]["verdict"], "absent")       # through normalize
        self.assertFalse(os.path.exists(os.path.join(self.runs_dir, folder, "verdicts", "decline-weather.1.json")))
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        self.assertEqual(data["cases"]["downhill-east-village"]["judged"], 1)
        self.assertEqual(data["cases"]["decline-weather"]["judged"], 0)
        self.assertEqual(data["summary"]["judge_usd"], 0)
        md = open(os.path.join(self.runs_dir, folder, "report.md"), encoding="utf-8").read()
        self.assertIn("judge claude-opus-5-5 subagents ×1", md)

        # The missing one, written now, imports on a second pass; the first is not filed twice.
        os.remove(weather["verdict"])
        code, out = self.import_(folder)
        self.assertEqual(code, 2)
        self.assertIn("decline-weather.1.verdict.json: missing: no verdict was written", out)
        self.assertIn("downhill-east-village run 1 already has a verdict", out)
        self.write(weather["verdict"], make_verdict(self.case("decline-weather"), label="declined"))
        code, out = self.import_(folder)
        self.assertEqual(code, 0, out)
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        self.assertEqual(data["cases"]["decline-weather"]["pass_rate"], 1.0)

    def test_only_unjudged_answers_are_exported_unless_again(self):
        folder = self.asked()
        with self.judge_server({}) as server:
            cl = judge.client("sk-ant-test", server.base_url)
            run.main(self.argv("judge", folder, "--case", "downhill-east-village"), say=[].append,
                     judge_client=cl, today=TODAY)
        api = json.load(open(os.path.join(self.runs_dir, folder, "verdicts", "downhill-east-village.1.json"),
                             encoding="utf-8"))
        self.assertEqual(api["judge"]["judged_by"], "api")
        manifest, _ = self.export(folder)
        self.assertEqual([t["case_id"] for t in manifest["tasks"]], ["decline-weather"])
        manifest, _ = self.export(folder, "--again", "--case", "downhill-east-village")
        self.assertEqual([(t["case_id"], t["replace"]) for t in manifest["tasks"]], [("downhill-east-village", True)])
        self.write(manifest["tasks"][0]["verdict"], make_verdict(make_case(), facts={"f1": "absent"}))
        code, out = self.import_(folder)
        self.assertEqual(code, 0, out)
        saved = json.load(open(os.path.join(self.runs_dir, folder, "verdicts", "downhill-east-village.1.json"),
                               encoding="utf-8"))
        self.assertEqual(saved["judge"]["judged_by"], "subagent")
        md = open(os.path.join(self.runs_dir, folder, "report.md"), encoding="utf-8").read()
        self.assertIn("judge claude-opus-5-5 subagents ×1", md)

    def test_a_chosen_folder_and_an_answer_asked_again_after_export(self):
        folder = self.asked()
        tdir = os.path.join(self.tmp.name, "tasks")
        manifest, out = self.export(folder, tdir)
        self.assertIn(f"judge {folder} --import {tdir}", out)
        for t in manifest["tasks"]:
            cid = t["case_id"]
            self.write(t["verdict"], make_verdict(make_case() if cid.startswith("downhill") else self.case(cid)))
        # The weather answer is replaced (asked again) after the export.
        rpath = os.path.join(self.runs_dir, folder, "responses", "decline-weather.1.json")
        rec = json.load(open(rpath, encoding="utf-8"))
        rec["asked_at"] = "2099-01-01T00:00:00"
        self.write(rpath, rec)
        code, out = self.import_(folder, tdir)
        self.assertEqual(code, 2)
        self.assertIn("the answer was asked again after the task was exported", out)
        self.assertTrue(os.path.exists(os.path.join(self.runs_dir, folder, "verdicts",
                                                    "downhill-east-village.1.json")))

    def test_old_verdicts_without_wrong_places_still_import_and_new_ones_are_scored_by_them(self):
        def post(url, params, json, timeout):
            if "weather" in json["messages"][-1]["content"]:
                return self.post(url, params, json, timeout)
            return Response(200, make_body(answer="[p:scarrs pizza]; not [p:keens steakhouse], it is in Midtown."))
        out = []
        clock = Clock()
        run.main(self.argv("run", "--no-judge"), say=out.append, post=post, sleep=clock.sleep, clock=clock,
                 today=TODAY)
        folder = sorted(os.listdir(self.runs_dir))[-1]
        manifest, _ = self.export(folder)
        weather, downhill = manifest["tasks"]
        self.write(downhill["verdict"], make_verdict(make_case()))                 # written before the field
        self.write(weather["verdict"], make_verdict(self.case("decline-weather"), label="declined"))
        code, out = self.import_(folder)
        self.assertEqual(code, 0, out)
        self.assertIn("downhill-east-village.1.verdict.json (no wrong_places, so every linked wrong place counts)",
                      out)
        self.assertNotIn("decline-weather.1.verdict.json (", out)                  # it has no wrong places
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        self.assertAlmostEqual(data["cases"]["downhill-east-village"]["scores"]["places"], 2 / 4 - 0.25)

        # Judged again with the field: the place was named to rule it out.
        manifest, _ = self.export(folder, "--again", "--case", "downhill-east-village")
        self.write(manifest["tasks"][0]["verdict"],
                   make_verdict(make_case(), wrong=[("keens steakhouse", "ruled_out")]))
        code, out = self.import_(folder)
        self.assertEqual(code, 0, out)
        self.assertNotIn("no wrong_places", out)
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        self.assertAlmostEqual(data["cases"]["downhill-east-village"]["scores"]["places"], 2 / 4)
        md = open(os.path.join(self.runs_dir, folder, "report.md"), encoding="utf-8").read()
        self.assertIn("wrong place named only to rule it out (not counted): keens steakhouse", md)
        self.assertNotIn("wrong places named: keens steakhouse", md)

    def test_import_without_an_export(self):
        folder = self.asked()
        code, out = self.import_(folder)
        self.assertEqual(code, 2)
        self.assertIn("export the tasks first", out)

    def test_the_schema_check(self):
        case = make_case()
        ok = make_verdict(case)
        self.assertEqual(tasks.validate(ok, judge.SCHEMA), [])
        bad = copy.deepcopy(ok)
        bad["path_traits"][0]["met"] = "yes"
        bad["extra"] = 1
        bad["unsupported_claims"] = {}
        self.assertEqual(tasks.validate(bad, judge.SCHEMA), [
            "verdict: 'extra' is not in the schema", "verdict.path_traits[0].met: must be true or false",
            "verdict.unsupported_claims: must be a list"])
        # wrong_places may be missing (an old verdict), but when given it is checked.
        new = make_verdict(case, wrong=[("keens steakhouse", "ruled_out")])
        self.assertEqual(tasks.validate(new, judge.SCHEMA), [])
        new["wrong_places"][0]["named_as"] = "mentioned"
        del new["wrong_places"][0]["evidence"]
        self.assertEqual(tasks.validate(new, judge.SCHEMA), [
            "verdict.wrong_places[0]: missing 'evidence'",
            "verdict.wrong_places[0].named_as: 'mentioned' must be one of recommended, ruled_out"])


# --------------------------------------------------------------- resuming a run
class Resume(Fixtures, unittest.TestCase):

    def started(self, post, *extra):
        out = []
        clock = Clock()
        run.main(self.argv("run", "--no-judge", *extra), say=out.append, post=post, sleep=clock.sleep,
                 clock=clock, today=TODAY)
        return sorted(os.listdir(self.runs_dir))[-1]

    def resume(self, folder, post, *extra, judge_client=None):
        out = []
        clock = Clock()
        code = run.main(self.argv("run", "--resume", folder, *extra), say=out.append, post=post,
                        judge_client=judge_client, sleep=clock.sleep, clock=clock, today=TODAY)
        return code, "\n".join(out)

    def counting(self, inner):
        asked = []

        def post(url, params, json, timeout):
            asked.append(json["messages"][-1]["content"])
            return inner(url, params, json, timeout)
        return post, asked

    def files(self, folder):
        d = os.path.join(self.runs_dir, folder)
        return {os.path.relpath(os.path.join(r, n), d): open(os.path.join(r, n), "rb").read()
                for r, _, ns in os.walk(d) for n in ns}

    def test_a_stopped_run_asks_only_what_it_never_asked(self):
        calls = iter([lambda: Response(200, make_body())])

        def first(url, params, json, timeout):
            nxt = next(calls, None)
            if nxt is None:
                raise requests.ConnectionError("server went away")
            return nxt()
        folder = self.started(first)                             # weather answered, downhill "not run"
        before = self.files(folder)
        post, asked = self.counting(self.post)
        code, out = self.resume(folder, post, "--no-judge")
        self.assertEqual(code, 0, out)
        self.assertEqual(asked, ["Which East Village places have gone downhill?"])
        after = self.files(folder)
        for name in ("meta.json", os.path.join("responses", "decline-weather.1.json")):
            self.assertEqual(before[name], after[name])            # kept as they were
        self.assertIn("resumes.json", after)
        md = open(os.path.join(self.runs_dir, folder, "report.md"), encoding="utf-8").read()
        self.assertNotIn("The run stopped early", md)              # the resume finished it
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        self.assertEqual(data["summary"]["errors"], 0)
        code, out = self.resume(folder, post, "--no-judge")
        self.assertIn("nothing left to ask", out)
        self.assertEqual(len(asked), 1)

    def test_a_missing_response_is_asked_and_repeats_are_kept(self):
        folder = self.started(self.post, "--repeat", "2")
        os.remove(os.path.join(self.runs_dir, folder, "responses", "downhill-east-village.2.json"))
        post, asked = self.counting(self.post)
        code, out = self.resume(folder, post, "--no-judge")
        self.assertEqual(code, 0, out)
        self.assertEqual(asked, ["Which East Village places have gone downhill?"])
        self.assertIn("1 questions left in run", out)
        self.assertEqual(len(os.listdir(os.path.join(self.runs_dir, folder, "responses"))), 4)

    def test_errors_are_asked_again_only_with_retry_errors(self):
        def flaky(url, params, json, timeout):
            if "weather" in json["messages"][-1]["content"]:
                return Response(502, {"detail": "The model could not be reached just now."})
            return Response(200, make_body())
        folder = self.started(flaky)
        post, asked = self.counting(self.post)
        code, out = self.resume(folder, post, "--no-judge")
        self.assertIn("nothing left to ask", out)
        self.assertIn("only with --retry-errors", out)
        self.assertEqual(asked, [])
        code, out = self.resume(folder, post, "--no-judge", "--retry-errors")
        self.assertEqual(asked, ["What's the weather tomorrow?"])
        self.assertIn("1 of them ended in an error before", out)
        replaced = os.listdir(os.path.join(self.runs_dir, folder, "replaced"))
        self.assertEqual(len(replaced), 1)
        self.assertTrue(replaced[0].startswith("decline-weather.1."))
        rec = json.load(open(os.path.join(self.runs_dir, folder, "responses", "decline-weather.1.json"),
                             encoding="utf-8"))
        self.assertEqual(rec["status"], 200)

    def test_a_resume_judges_what_it_asks_through_the_api(self):
        def down(url, params, json, timeout):
            raise requests.ConnectionError("refused")
        folder = self.started(down)
        with self.judge_server({"decline-weather": {"label": "declined"}}) as server:
            cl = judge.client("sk-ant-test", server.base_url)
            code, out = self.resume(folder, self.post, judge_client=cl)
            judged = len(server.requests)
        self.assertEqual(code, 0, out)
        self.assertEqual(judged, 2)
        data = json.load(open(os.path.join(self.runs_dir, folder, "run.json"), encoding="utf-8"))
        self.assertEqual(data["summary"]["passed_cases"], 2)

    def test_retry_errors_needs_resume(self):
        out = []
        self.assertEqual(run.main(self.argv("run", "--retry-errors", "--no-judge"), say=out.append), 2)
        self.assertIn("--retry-errors goes with --resume", "\n".join(out))


if __name__ == "__main__":
    unittest.main()
