"""Ask eval cases: load them and check them against the contract.

A case is one JSON file in eval/ask/cases/, named by its id. Several people
write them by hand, so every problem is reported as "file: field: what is
wrong" and every problem in a file is reported at once, not just the first.
Errors stop a case from running; warnings are things the contract asks for
loosely (an answer's length, a step without its SQL) and only get printed.
"""

import datetime as dt
import hashlib
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
CASES_DIR = os.path.join(HERE, "cases")

CATEGORIES = ("lookup", "constraints", "area", "temporal", "aggregate", "compare", "thin", "trap", "followup")
OUTCOMES = ("answered", "declined", "no_data")
TOOLS = ("search", "place", "read", "sql", "scan")
WEIGHTS = ("must", "should")
PLACE_LISTS = ("must", "good", "wrong")

ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
EVIDENCE = re.compile(r"t[13]_[0-9a-z]+|path:\d+")
# What the endpoint accepts (app/routers/ask.py): a question is at most 1,000
# characters. A case the endpoint would refuse with a 422 is caught here.
MAX_QUESTION = 1000

TOP_KEYS = {"id", "city", "category", "messages", "why_hard", "as_of", "reference", "expect"}
REFERENCE_KEYS = {"answer", "facts", "places", "must_say", "must_not_say", "path"}
EXPECT_KEYS = {"outcome", "tools_required", "tools_forbidden", "max_rounds", "max_usd", "path_traits"}


class Problems:
    """Errors and warnings for one file, each as "field: message"."""

    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, field, msg):
        self.errors.append(f"{field}: {msg}")

    def warn(self, field, msg):
        self.warnings.append(f"{field}: {msg}")


def _cities():
    try:
        import subreddits
        return set(subreddits.SUBREDDITS)
    except Exception:          # run from somewhere the repo root is not on the path
        return {"FoodNYC"}


def _text(p, obj, key, field, required=True):
    v = obj.get(key) if isinstance(obj, dict) else None
    if v is None:
        if required:
            p.error(field, "missing")
        return None
    if not isinstance(v, str) or not v.strip():
        p.error(field, "must be a non-empty string")
        return None
    return v


def _list(p, obj, key, field, required=True):
    v = obj.get(key) if isinstance(obj, dict) else None
    if v is None:
        if required:
            p.error(field, "missing")
        return []
    if not isinstance(v, list):
        p.error(field, "must be a list")
        return []
    return v


def _extra(p, obj, allowed, field):
    for k in sorted(set(obj) - allowed):
        p.warn(f"{field}.{k}" if field else k, "not in the contract (a typo?)")


def check(case, filename=None, today=None):
    """Problems for one parsed case. `filename` is the file's base name, whose
    stem must equal the id."""
    p = Problems()
    today = today or dt.date.today()
    if not isinstance(case, dict):
        p.error("(file)", "must hold one JSON object")
        return p
    _extra(p, case, TOP_KEYS, "")

    cid = _text(p, case, "id", "id")
    if cid is not None:
        if not ID.fullmatch(cid):
            p.error("id", f"{cid!r} must be lowercase letters and digits joined by single hyphens")
        if filename and os.path.splitext(filename)[0] != cid:
            p.error("id", f"{cid!r} does not match the file name {filename!r}")

    city = _text(p, case, "city", "city")
    if city is not None and city not in _cities():
        p.error("city", f"{city!r} is not a known subreddit ({', '.join(sorted(_cities()))})")

    category = _text(p, case, "category", "category")
    if category is not None and category not in CATEGORIES:
        p.error("category", f"{category!r} must be one of {', '.join(CATEGORIES)}")

    messages = _list(p, case, "messages", "messages")
    if "messages" in case and isinstance(case["messages"], list) and not messages:
        p.error("messages", "must hold at least the question")
    for i, m in enumerate(messages):
        f = f"messages[{i}]"
        if not isinstance(m, dict):
            p.error(f, "must be an object with role and content")
            continue
        want = "user" if i % 2 == 0 else "assistant"
        if m.get("role") != want:
            p.error(f"{f}.role", f"must be {want!r}: turns alternate, starting with the user")
        content = _text(p, m, "content", f"{f}.content")
        if content and m.get("role") == "user" and len(content) > MAX_QUESTION:
            p.error(f"{f}.content", f"a question can be at most {MAX_QUESTION} characters (the endpoint's limit)")
        _extra(p, m, {"role", "content"}, f)
    if messages and isinstance(messages[-1], dict) and messages[-1].get("role") != "user":
        p.error("messages", "the last message must be the user's")
    if category == "followup" and len(messages) < 3:
        p.warn("messages", "a followup case usually has an earlier question and answer")

    _text(p, case, "why_hard", "why_hard")

    as_of = _text(p, case, "as_of", "as_of")
    if as_of is not None:
        try:
            d = dt.date.fromisoformat(as_of)
            if d > today:
                p.error("as_of", f"{as_of} is in the future")
        except ValueError:
            p.error("as_of", f"{as_of!r} must be a date as YYYY-MM-DD")

    ref = case.get("reference")
    if not isinstance(ref, dict):
        p.error("reference", "missing" if ref is None else "must be an object")
        ref = {}
    else:
        _extra(p, ref, REFERENCE_KEYS, "reference")
    answer = _text(p, ref, "answer", "reference.answer") if ref else None
    if answer is not None:
        words = len(answer.split())
        if not 100 <= words <= 250:
            p.warn("reference.answer", f"{words} words; the contract asks for 100 to 250")

    steps = _check_path(p, ref)
    _check_facts(p, ref, steps)
    _check_places(p, ref)
    for key in ("must_say", "must_not_say"):
        for i, s in enumerate(_list(p, ref, key, f"reference.{key}") if ref else []):
            if not isinstance(s, str) or not s.strip():
                p.error(f"reference.{key}[{i}]", "must be a non-empty string")

    _check_expect(p, case.get("expect"))
    return p


def _check_path(p, ref):
    """The step numbers the path has, for checking "path:<n>" evidence."""
    steps = set()
    path = _list(p, ref, "path", "reference.path") if ref else []
    if ref and "path" in ref and isinstance(ref["path"], list) and not path:
        p.error("reference.path", "must hold at least one step")
    for i, s in enumerate(path):
        f = f"reference.path[{i}]"
        if not isinstance(s, dict):
            p.error(f, "must be an object with step, did, sql, found")
            continue
        n = s.get("step")
        if not isinstance(n, int) or isinstance(n, bool):
            p.error(f"{f}.step", "must be a whole number")
        else:
            if n != i + 1:
                p.error(f"{f}.step", f"is {n}; steps are numbered 1, 2, 3 ... in order")
            steps.add(n)
        _text(p, s, "did", f"{f}.did")
        _text(p, s, "found", f"{f}.found")
        if s.get("sql") is None:
            p.warn(f"{f}.sql", "missing: every query that contributed should carry its exact SQL")
        elif not isinstance(s["sql"], str):
            p.error(f"{f}.sql", "must be a string")
        _extra(p, s, {"step", "did", "sql", "found"}, f)
    return steps


def _check_facts(p, ref, steps):
    facts = _list(p, ref, "facts", "reference.facts") if ref else []
    if ref and isinstance(ref.get("facts"), list) and not 3 <= len(facts) <= 10:
        p.error("reference.facts", f"has {len(facts)}; the contract asks for 3 to 10")
    seen = set()
    for i, f_ in enumerate(facts):
        f = f"reference.facts[{i}]"
        if not isinstance(f_, dict):
            p.error(f, "must be an object with id, claim, weight, evidence")
            continue
        fid = _text(p, f_, "id", f"{f}.id")
        if fid is not None:
            if fid in seen:
                p.error(f"{f}.id", f"{fid!r} is used twice")
            seen.add(fid)
        _text(p, f_, "claim", f"{f}.claim")
        if f_.get("weight") not in WEIGHTS:
            p.error(f"{f}.weight", f"must be one of {', '.join(WEIGHTS)}")
        evidence = _list(p, f_, "evidence", f"{f}.evidence")
        if isinstance(f_.get("evidence"), list) and not evidence:
            p.error(f"{f}.evidence", "must name at least one comment, thread or path step")
        for j, e in enumerate(evidence):
            if not isinstance(e, str) or not EVIDENCE.fullmatch(e):
                p.error(f"{f}.evidence[{j}]", f"{e!r} must be t1_..., t3_... or path:<step>")
            elif e.startswith("path:") and int(e[5:]) not in steps:
                p.error(f"{f}.evidence[{j}]", f"{e!r} names a step the path does not have")
        if f_.get("note") is not None and not isinstance(f_["note"], str):
            p.error(f"{f}.note", "must be a string")
        _extra(p, f_, {"id", "claim", "weight", "evidence", "note"}, f)


def _check_places(p, ref):
    places = ref.get("places") if ref else None
    if places is None:
        if ref:
            p.error("reference.places", "missing (use empty lists for none)")
        return
    if not isinstance(places, dict):
        p.error("reference.places", "must be an object with must, good, wrong")
        return
    _extra(p, places, set(PLACE_LISTS), "reference.places")
    where = {}
    for name in PLACE_LISTS:
        items = _list(p, places, name, f"reference.places.{name}")
        for i, it in enumerate(items):
            f = f"reference.places.{name}[{i}]"
            if not isinstance(it, dict):
                p.error(f, "must be an object with entity_key and why")
                continue
            key = _text(p, it, "entity_key", f"{f}.entity_key")
            _text(p, it, "why", f"{f}.why")
            _extra(p, it, {"entity_key", "why"}, f)
            if key is None:
                continue
            if "[" in key or "]" in key:
                p.error(f"{f}.entity_key", "a key never holds brackets: write the key alone, not [p:...]")
            elif key != key.strip() or key != key.lower():
                p.warn(f"{f}.entity_key", f"{key!r}: stored keys are lowercase with no outer spaces")
            if key in where:
                p.error(f"{f}.entity_key", f"{key!r} is already in places.{where[key]}")
            where.setdefault(key, name)


def _check_expect(p, expect):
    if not isinstance(expect, dict):
        p.error("expect", "missing" if expect is None else "must be an object")
        return
    _extra(p, expect, EXPECT_KEYS, "expect")
    if expect.get("outcome") not in OUTCOMES:
        p.error("expect.outcome", f"must be one of {', '.join(OUTCOMES)}")
    named = {}
    for key in ("tools_required", "tools_forbidden"):
        for i, t in enumerate(_list(p, expect, key, f"expect.{key}")):
            if t not in TOOLS:
                p.error(f"expect.{key}[{i}]", f"{t!r} must be one of {', '.join(TOOLS)}")
            elif t in named and named[t] != key:
                p.error(f"expect.{key}[{i}]", f"{t!r} is both required and forbidden")
            named.setdefault(t, key)
    rounds = expect.get("max_rounds")
    if not isinstance(rounds, int) or isinstance(rounds, bool) or rounds < 1:
        p.error("expect.max_rounds", "must be a whole number of at least 1")
    usd = expect.get("max_usd")
    if not isinstance(usd, (int, float)) or isinstance(usd, bool) or usd <= 0:
        p.error("expect.max_usd", "must be a number of dollars above 0")
    traits = _list(p, expect, "path_traits", "expect.path_traits")
    if isinstance(expect.get("path_traits"), list) and not 2 <= len(traits) <= 5:
        p.error("expect.path_traits", f"has {len(traits)}; the contract asks for 2 to 5")
    seen = set()
    for i, t in enumerate(traits):
        f = f"expect.path_traits[{i}]"
        if not isinstance(t, dict):
            p.error(f, "must be an object with id, trait, weight")
            continue
        tid = _text(p, t, "id", f"{f}.id")
        if tid is not None:
            if tid in seen:
                p.error(f"{f}.id", f"{tid!r} is used twice")
            seen.add(tid)
        _text(p, t, "trait", f"{f}.trait")
        if t.get("weight") not in WEIGHTS:
            p.error(f"{f}.weight", f"must be one of {', '.join(WEIGHTS)}")
        _extra(p, t, {"id", "trait", "weight"}, f)


def read(path, today=None):
    """(case or None, Problems) for one file."""
    p = Problems()
    try:
        with open(path, encoding="utf-8") as f:
            case = json.load(f)
    except json.JSONDecodeError as e:
        p.error("(file)", f"not valid JSON: {e.msg} at line {e.lineno}, column {e.colno}")
        return None, p
    except OSError as e:
        p.error("(file)", f"cannot be read: {e}")
        return None, p
    p = check(case, os.path.basename(path), today)
    return case, p


def load_all(folder=CASES_DIR, today=None):
    """[(path, case or None, Problems)] for every .json file in `folder`,
    sorted by name, with ids used by two files reported on both."""
    out = []
    if not os.path.isdir(folder):
        return out
    for name in sorted(os.listdir(folder)):
        if name.endswith(".json"):
            path = os.path.join(folder, name)
            case, p = read(path, today)
            out.append((path, case, p))
    owners = {}
    for path, case, _ in out:
        if isinstance(case, dict) and isinstance(case.get("id"), str):
            owners.setdefault(case["id"], []).append(os.path.basename(path))
    for path, case, p in out:
        if isinstance(case, dict) and len(owners.get(case.get("id"), [])) > 1:
            p.error("id", f"{case['id']!r} is used by {', '.join(owners[case['id']])}")
    return out


def question(case):
    """The question being asked: the last message."""
    return case["messages"][-1]["content"]


def ref_hash(case):
    """A short fingerprint of what a case asks and expects, so a comparison
    with the baseline can tell when the reference itself was changed."""
    body = json.dumps({k: case.get(k) for k in ("messages", "city", "reference", "expect")},
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:12]


def age_days(case, today=None):
    try:
        return ((today or dt.date.today()) - dt.date.fromisoformat(case["as_of"])).days
    except (KeyError, TypeError, ValueError):
        return None
