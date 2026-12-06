"""Judging by agents instead of the API: export a task per answer, import the verdicts.

Inside a Claude Code session the judge can be an Opus subagent rather than a
paid API call. `export` writes one self-contained task file per answer: the
API judge's instructions (judge.SYSTEM) and message (judge.user_text) word
for word, the verdict's JSON schema, and the one path the verdict is to be
written to. An agent that knows nothing else can do it from that file.
A manifest beside the tasks lists them, for whoever hands them out.

`import_verdicts` reads what the agents wrote, checks each against the same
schema, passes it through the same judge.normalize as an API verdict, and
saves it where API verdicts go, marked judged_by "subagent" at no cost. A
verdict that is missing, is not JSON, breaks the schema, or was written for
an answer that has since been asked again, is reported and left unjudged.
"""

import datetime as dt
import hashlib
import json
import os
import re

from eval.ask import judge as judge_mod

MANIFEST = "manifest.json"
TASK_DIR = "judge_tasks"


def task_name(cid, rep):
    return f"{cid}.{rep}"


def answer_hash(rec):
    """A fingerprint of the saved answer, so a verdict written for one answer
    is never filed against another asked later in its place."""
    body = rec.get("body") or {}
    data = json.dumps([rec.get("asked_at"), body.get("answer"), body.get("trace", {}).get("size")],
                      ensure_ascii=False, default=str)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]


def task_text(case, body, rep, verdict_path, model):
    schema = json.dumps(judge_mod.SCHEMA, indent=1)
    return "\n".join([
        f"# Judge task: {case['id']}, run {rep}",
        "",
        f"You are the judge for one answer from an evaluation of Ask, a restaurant site's question answering. "
        f"This file holds everything you need. Do not open other files, run commands or queries, or search the "
        f"web: judge only from what is written here. (The task was written for {model}.)",
        "",
        "When you have decided, write your verdict to this path, and write nothing anywhere else:",
        "",
        f"    {verdict_path}",
        "",
        "That file must hold only one JSON object that matches the schema at the end of this file: no Markdown "
        "code fence, no words before or after it. Every property in the schema is required, and no other "
        "property is allowed. Use the ids given below (f1..., t1..., S1..., N1...) exactly.",
        "",
        "## Instructions",
        "",
        judge_mod.SYSTEM,
        "",
        "## The case and the answer",
        "",
        judge_mod.user_text(case, body),
        "",
        "## Verdict schema (JSON Schema)",
        "",
        "```json",
        schema,
        "```",
        "",
        f"Write only the verdict JSON to {verdict_path}",
        "",
    ])


def export(run_dir, out_dir, todo, model):
    """Write a task file for each (case, record) in `todo` and the manifest.
    Returns the manifest's task entries."""
    os.makedirs(out_dir, exist_ok=True)
    entries = []
    for case, rec, again in todo:
        name = task_name(case["id"], rec["rep"])
        task = os.path.abspath(os.path.join(out_dir, name + ".md"))
        verdict = os.path.abspath(os.path.join(out_dir, name + ".verdict.json"))
        with open(task, "w", encoding="utf-8") as f:
            f.write(task_text(case, rec["body"], rec["rep"], verdict, model))
        entries.append({"case_id": case["id"], "rep": rec["rep"], "task": task, "verdict": verdict,
                        "answer": answer_hash(rec), "replace": again,
                        "already_written": os.path.exists(verdict)})
    manifest = {"run": os.path.basename(run_dir), "created": dt.datetime.now().isoformat(timespec="seconds"),
                "model": model, "tasks": entries}
    with open(os.path.join(out_dir, MANIFEST), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)
    return entries


# --------------------------------------------------------------- checking a verdict
def validate(value, schema, path="verdict"):
    """Ways `value` breaks `schema` (the subset judge.SCHEMA uses: object,
    array, string, boolean, enum, required, additionalProperties false)."""
    t = schema.get("type")
    if t == "object":
        if not isinstance(value, dict):
            return [f"{path}: must be an object"]
        props = schema.get("properties") or {}
        errs = [f"{path}: missing {k!r}" for k in schema.get("required") or [] if k not in value]
        if schema.get("additionalProperties") is False:
            errs += [f"{path}: {k!r} is not in the schema" for k in value if k not in props]
        for k, sub in props.items():
            if k in value:
                errs += validate(value[k], sub, f"{path}.{k}")
        return errs
    if t == "array":
        if not isinstance(value, list):
            return [f"{path}: must be a list"]
        return [e for i, x in enumerate(value) for e in validate(x, schema.get("items") or {}, f"{path}[{i}]")]
    if t == "string" and not isinstance(value, str):
        return [f"{path}: must be a string"]
    if t == "boolean" and not isinstance(value, bool):
        return [f"{path}: must be true or false"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: {value!r} must be one of {', '.join(map(str, schema['enum']))}"]
    return []


_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(.*)\n\s*```\s*$", re.S)


def read_verdict(path):
    """(verdict, problem): the parsed verdict, or a sentence saying why not.
    A verdict wrapped in one Markdown code fence is taken out of it: the
    task says not to, but the JSON inside is what was asked for."""
    if not os.path.exists(path):
        return None, "missing: no verdict was written"
    try:
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        return None, f"cannot be read: {e}"
    m = _FENCE.match(text)
    if m:
        text = m.group(1)
    try:
        value = json.loads(text)
    except ValueError as e:
        return None, f"not valid JSON: {e}"
    errs = validate(value, judge_mod.SCHEMA)
    if errs:
        more = f" (and {len(errs) - 5} more)" if len(errs) > 5 else ""
        return None, "does not match the schema: " + "; ".join(errs[:5]) + more
    return value, None


def unruled(verdict):
    """How many facts, traits and items a normalized verdict has no ruling on."""
    return sum(1 for k in ("facts", "path_traits", "must_say", "must_not_say")
               for v in verdict[k].values() if v.get("missing"))
