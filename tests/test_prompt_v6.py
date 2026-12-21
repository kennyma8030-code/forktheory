"""Production's v6 prompt is the benchmarked round 4, byte for byte. No database, no network.

prompts_v6/ holds copies of the benchmark branch's files. These tests pin
their hashes, and, where the extraction-v6 branch is in this repository,
compare them with it directly, so a silent edit to either side fails here.
They also render a set of hand-built comment records with production's
renderer and the benchmark's and compare the bytes.
"""

import hashlib
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest

from fakes import ROOT

import prompt_v6
import subreddits

BRANCH = "extraction-v6"
# sha256 of each vendored file as committed on extraction-v6 (round 4).
PINNED = {
    "v6_common.py": "34d3f022ec6d05f475095ba8c0a92b5cb3306c2909ca4068deb5735833a5fb82",
    "v6_comment.py": "03f99234d259754da1bf07a315cf83e1d6b74bc5ef3df5649189dc05a4f0c5e1",
    "v6_schema.json": "e43496c297abadcf0c75f9c2562aa95ae3e3fe5e3f229dd156a3a9b7482382ba",
    "v6_adapter.py": "eed7001389d866356ea4825af7149b8d45fb69bf4a936272b0f3258d30dfe99d",
}
ON_BRANCH = {"v6_common.py": "eval/prompts/v6_common.py", "v6_comment.py": "eval/prompts/v6_comment.py",
             "v6_schema.json": "eval/prompts/v6_schema.json", "v6_adapter.py": "eval/v6_adapter.py"}


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def branch_file(path):
    """The file's bytes on the benchmark branch, or None when the branch is not here.
    A worktree often has only the remote-tracking ref, so that is tried too."""
    for ref in (BRANCH, f"origin/{BRANCH}"):
        r = subprocess.run(["git", "-C", ROOT, "show", f"{ref}:{path}"], capture_output=True)
        if r.returncode == 0:
            return r.stdout
    return None


def benchmark_module():
    """eval/prompts/v6_comment.py as the benchmark ran it: loaded from the branch
    when it is here, else from the vendored copy (whose bytes are pinned above)."""
    blobs = {n: branch_file(p) for n, p in ON_BRANCH.items() if n != "v6_adapter.py"}
    d = tempfile.mkdtemp()
    for n, b in blobs.items():
        src = b if b is not None else open(os.path.join(ROOT, "prompts_v6", n), "rb").read()
        with open(os.path.join(d, n), "wb") as f:
            f.write(src)
    spec = importlib.util.spec_from_file_location("bench_v6_comment", os.path.join(d, "v6_comment.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Hashes(unittest.TestCase):
    def test_prompt_hashes_are_round_four(self):
        self.assertEqual(prompt_v6.PROMPT_HASH, "979dcd6b9267")
        self.assertEqual(prompt_v6.PROMPT_HASH_POST, "436d834d7edd")
        for text, h in ((prompt_v6.SYSTEM_PROMPT, prompt_v6.PROMPT_HASH),
                        (prompt_v6.SYSTEM_PROMPT_POST, prompt_v6.PROMPT_HASH_POST)):
            self.assertEqual(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], h)

    def test_vendored_files_are_pinned(self):
        for name, want in PINNED.items():
            self.assertEqual(sha(os.path.join(ROOT, "prompts_v6", name)), want, name)

    def test_vendored_files_match_the_branch(self):
        found = 0
        for name, path in ON_BRANCH.items():
            blob = branch_file(path)
            if blob is None:
                continue
            found += 1
            with open(os.path.join(ROOT, "prompts_v6", name), "rb") as f:
                self.assertEqual(f.read(), blob, f"prompts_v6/{name} differs from {BRANCH}:{path}")
        if not found:
            self.skipTest(f"branch {BRANCH} is not in this repository; the pinned hashes still apply")

    def test_schema_equals_the_branch(self):
        blob = branch_file(ON_BRANCH["v6_schema.json"])
        if blob is None:
            self.skipTest(f"branch {BRANCH} is not in this repository")
        self.assertEqual(prompt_v6.SCHEMA, json.loads(blob))

    def test_settings_are_the_benchmarks(self):
        self.assertEqual((prompt_v6.MODEL, prompt_v6.EFFORT, prompt_v6.MAX_TOKENS),
                         ("claude-haiku-5-5", "medium", 16000))


def rec(body, author="me", ancestors=(), total=None, title="Best dumplings?", selftext="Looking for spots.",
        thread_author="op"):
    chain = list(ancestors)
    return {"call_key": "comment:t1_x", "comment_id": "t1_x", "thread_id": "t3_x", "author": author,
            "body": body, "title": title, "selftext": selftext, "thread_author": thread_author,
            "ancestors": chain, "ancestors_total": len(chain) if total is None else total}


def anc(i, author="someone", body=None, state="ok"):
    return {"id": f"t1_a{i}", "author": author, "body": body if body is not None else f"ancestor {i}",
            "state": state}


RECORDS = [
    rec("keens"),
    rec("+1"),
    rec("Golden Lotus, obviously", selftext=None),
    rec("x", selftext="[removed]"),
    rec("long post", selftext="word " * 600, title="  A   title\nwith  breaks  "),
    rec("I wrote this post", author="op"),
    rec("> they said Copperline is mid\n> second line\n\nhard disagree, it's great\n>trailing quote"),
    rec("reply", ancestors=[anc(1, author="op"), anc(2, author="me"), anc(3)]),
    rec("reply to deleted", ancestors=[anc(1, state="deleted", body=None)]),
    rec("reply to missing", ancestors=[{"id": "t1_gone", "author": None, "body": None, "state": "missing"},
                                       anc(2)]),
    rec("deep", ancestors=[anc(i) for i in range(1, 7)], total=9),
    rec("long parent", ancestors=[anc(1, body="grandparent " * 60), anc(2, body="parent " * 400)]),
    rec("[deleted] author", author="[deleted]", thread_author="[deleted]"),
    rec("unicode 南翔 🥟 très", ancestors=[anc(1, body="line one\r\nline\ttwo")]),
]


class Rendering(unittest.TestCase):
    def test_comment_rendering_matches_the_benchmark(self):
        bench = benchmark_module()
        for r in RECORDS:
            self.assertEqual(prompt_v6.build_user_message(r), bench.build_user_message(r), r["body"])
        self.assertEqual(prompt_v6.SYSTEM_PROMPT, bench.SYSTEM_PROMPT)
        self.assertEqual(prompt_v6.SYSTEM_PROMPT_POST, bench.SYSTEM_PROMPT_POST)

    def test_input_format(self):
        m = prompt_v6.build_user_message(RECORDS[7])
        self.assertIn('<post_title>Best dumplings?</post_title>', m)
        self.assertIn("[1] OP: ancestor 1", m)
        self.assertIn("[2] you, earlier: ancestor 2", m)
        self.assertIn("[3] another user: ancestor 3", m)
        self.assertTrue(m.endswith("<comment_to_extract>\nreply\n</comment_to_extract>"))
        self.assertIn('author="you"', prompt_v6.build_user_message(RECORDS[5]))
        self.assertIn("(4 earlier comments not shown)", prompt_v6.build_user_message(RECORDS[10]))
        self.assertIn("(a deleted comment)", prompt_v6.build_user_message(RECORDS[8]))
        self.assertIn("(a comment that is not available)", prompt_v6.build_user_message(RECORDS[9]))
        self.assertIn("<quote>they said Copperline is mid second line</quote>",
                      prompt_v6.build_user_message(RECORDS[6]))
        body = prompt_v6.build_user_message(RECORDS[4]).split("<post_body>")[1].split("</post_body>")[0]
        self.assertEqual(len(body), 1200 - 1 + 4)       # cut at 1,200, trailing space stripped, " ..."

    def test_post_mode(self):
        bench = benchmark_module()
        for title, body in (("Is PlaceAlpha worth it?", "Thinking of going " * 400), ("Title only", None),
                            ("Removed", "[removed]")):
            self.assertEqual(prompt_v6.render("post", (title, body, "op"))[1], bench.build_post_message(title, body))
        system, user, h = prompt_v6.render("post", ("Is PlaceAlpha worth it?", "Going Friday", "op"))
        self.assertEqual((system, h), (prompt_v6.SYSTEM_PROMPT_POST, "436d834d7edd"))
        self.assertEqual(user, "<post_title>Is PlaceAlpha worth it?</post_title>\n<post_body>Going Friday</post_body>")


class ThreadPrompt(unittest.TestCase):
    """prompts_v6/v6_thread.py is the round-4 thread prompt plus exactly the
    additions in tests/v6_thread_additions.py. The file checks out with LF
    endings (.gitattributes), so its bytes hash the same on every machine."""

    PINNED = "03f960a40ca900faa88f0a2e3417922030696761a384c65a2d4e7bd15c5fbc2a"
    ROUND4 = "b72ba75edf3964ac902281d8562e77ea311877c56424d0400bb1032e053d75ed"   # the branch's file
    PATH = "eval/prompts/v6_thread.py"

    def round4(self):
        blob = branch_file(self.PATH)
        if blob is None:
            self.skipTest(f"branch {BRANCH} is not in this repository; the pinned hash still applies")
        return blob

    def round4_module(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "v6_thread.py"), "wb") as f:
            f.write(self.round4())
        for n in ("v6_common.py", "v6_schema.json"):
            with open(os.path.join(d, n), "wb") as f:
                f.write(open(os.path.join(ROOT, "prompts_v6", n), "rb").read())
        spec = importlib.util.spec_from_file_location("bench_v6_thread", os.path.join(d, "v6_thread.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_vendored_file_is_pinned(self):
        self.assertEqual(sha(os.path.join(ROOT, "prompts_v6", "v6_thread.py")), self.PINNED)
        self.assertEqual(prompt_v6.PROMPT_HASH_THREAD, "bcd9f96bfd29")
        self.assertEqual(hashlib.sha256(prompt_v6.SYSTEM_PROMPT_THREAD.encode()).hexdigest()[:12],
                         prompt_v6.PROMPT_HASH_THREAD)

    def test_it_is_round_four_plus_the_listed_additions(self):
        import v6_thread_additions as A
        blob = self.round4()
        self.assertEqual(hashlib.sha256(blob).hexdigest(), self.ROUND4)
        with open(os.path.join(ROOT, "prompts_v6", "v6_thread.py"), "rb") as f:
            self.assertEqual(A.apply(blob.decode("utf-8")).encode("utf-8"), f.read())

    def test_prompt_differs_from_round_four_only_by_post_item_and_quoted_replies(self):
        import v6_thread_additions as A
        r4 = self.round4_module()
        block = prompt_v6.SYSTEM_PROMPT_THREAD.split("<post_item>")[1].split("</post_item>\n\n")[0]
        stripped = prompt_v6.SYSTEM_PROMPT_THREAD.replace("<post_item>" + block + "</post_item>\n\n", "")
        fields = prompt_v6.thread.COMPARISON_FIELDS + "\n"
        self.assertEqual(stripped.count(fields + "</fields>"), 1)
        stripped = stripped.replace(fields, "")
        # The <input> sentence and the thread example on quoted replies, put back as round 4 had them.
        for old, new in A.ADDITIONS[-3:]:
            self.assertEqual(stripped.count(new), 1)
            stripped = stripped.replace(new, old)
        self.assertEqual(stripped, r4.SYSTEM_PROMPT)
        # What the prompt shows is what the renderer draws.
        self.assertIn("(reply to u/zed, quoted above)", prompt_v6.SYSTEM_PROMPT_THREAD)
        self.assertIn(prompt_v6.thread.CONTEXT_HEADER + "\nu/zed: ", prompt_v6.SYSTEM_PROMPT_THREAD)
        self.assertNotIn("not in this chunk: ", prompt_v6.SYSTEM_PROMPT_THREAD)
        self.assertNotEqual(prompt_v6.PROMPT_HASH_THREAD, r4.PROMPT_HASH)
        # The comparison lists are the last things written of a mention, and the only schema change.
        s = json.loads(json.dumps(prompt_v6.SCHEMA_THREAD))
        m = s["$defs"]["mention"]
        keys = ["better_than", "worse_than"]
        self.assertEqual((list(m["properties"])[-2:], m["required"][-2:]), (keys, keys))
        for k in keys:
            self.assertEqual(m["properties"].pop(k), {"type": "array", "items": {"type": "string"}})
            m["required"].remove(k)
        self.assertEqual(s, r4.SCHEMA)
        # The post-mode sentences it borrows, word for word.
        post_input = prompt_v6.SYSTEM_PROMPT_POST.split("<input>\n")[1].split("\n</input>")[0]
        for sentence in ("Extract the places the post names and what the poster says about them, their own "
                         "visits and verdicts included.",
                         'A place the post only asks about ("is X worth it?") is a mention with opinion "none".'):
            self.assertIn(sentence, post_input)
            self.assertIn(sentence, block)

    def test_rendering_without_the_additions_is_round_fours(self):
        r4 = self.round4_module()
        # Round 4 cut a chunk's own comments at MAX_COMMENT_CHARS; production
        # cuts them at MEMBER_CHARS, and that is the only rendering difference.
        r4.MAX_COMMENT_CHARS = prompt_v6.thread.MEMBER_CHARS
        rows = [{"comment_id": "t1_a", "parent_comment_id": None, "author": "ann", "body": "Golden Lotus " * 200},
                {"comment_id": "t1_c", "parent_comment_id": "t1_b", "author": "cal", "body": "meh"},
                {"comment_id": "t1_b", "parent_comment_id": "t1_a", "author": "bob", "body": "pepper house"},
                {"comment_id": "t1_d", "parent_comment_id": "t1_z", "author": None, "body": "who?"},
                {"comment_id": "t1_e", "parent_comment_id": "t1_y", "author": "eve", "body": "x"}]
        outside = {"t1_z": {"author": "zed", "body": "Noodle Lab for knife-cut " * 20}, "t1_y": None}
        for title, body in (("Best noodles?", "In Queens " * 200), ("Title", None)):
            self.assertEqual(prompt_v6.thread.render_chunk(title, body, rows, outside),
                             r4.render_chunk(title, body, rows, outside))

    def test_member_cap_leaves_the_prompt_hash_alone(self):
        """Members are cut at 6,000 and quoted context at 1,500, and none of it
        is in the system prompt: a new hash would send every item of the
        thread backlog out again (extract_v6.py --redo-cut-before relies on it)."""
        T = prompt_v6.thread
        self.assertEqual((T.MEMBER_CHARS, T.CONTEXT_CHARS, T.MAX_COMMENT_CHARS), (6000, 1500, 1500))
        self.assertEqual(prompt_v6.PROMPT_HASH_THREAD, "bcd9f96bfd29")
        for n in ("1500", "1,500", "6000", "6,000"):
            self.assertNotIn(n, prompt_v6.SYSTEM_PROMPT_THREAD)
        long = " ".join(f"Place{i:04d}" for i in range(600))          # 5,999 characters
        rows = [{"comment_id": "t1_a", "parent_comment_id": "t1_q", "author": "ann", "body": long},
                {"comment_id": "t1_b", "parent_comment_id": None, "author": "bob", "body": long + " PlaceTail"}]
        user, _ = T.render_chunk("t", None, rows, {"t1_q": {"author": "zed", "body": long, "quoted": True}},
                                 above=[(0, "zed", long, None)])
        self.assertIn("[1] u/ann (reply to u/zed, quoted above): " + long + "\n", user)   # whole
        self.assertIn("[2] u/bob: " + long[:6000].rstrip() + " ...", user)                 # cut at 6,000
        self.assertNotIn("PlaceTail", user)
        quoted = user.split(T.CONTEXT_HEADER + "\n")[1].split("\n")[0]
        self.assertEqual(quoted, 'u/zed: "' + long[:1500].rstrip() + ' ..."')               # context at 1,500

    def test_every_city_still_knows_the_hash_its_stored_rows_have(self):
        # As counted on production before the comparison fields.
        stored = {"FoodNYC": "d92ec8610d8c", "chicagofood": "2652c8543e04", "FoodLosAngeles": "92f078568ac9",
                  "austinfood": "02cef68b771c", "denverfood": "463b7ad4eaa7", "FoodSanDiego": "e5f320c6f997",
                  "FoodToronto": "bdef704751ae"}
        for sub, ph in stored.items():
            self.assertEqual(prompt_v6.thread_hashes_read(sub), [prompt_v6.thread_prompt(sub)[1], ph])

    def test_settings(self):
        self.assertEqual((prompt_v6.THREAD_MAX_TOKENS, prompt_v6.THREAD_EFFORT, prompt_v6.THREAD_EFFORTS),
                         (32000, "medium", ("low", "medium")))


class CityPrompts(unittest.TestCase):
    """The subreddit of a comment or post decides the city its prompt is
    about, in every mode, and r/FoodNYC's prompts are still the benchmarked
    ones, byte for byte."""

    HOME = {"comment": "979dcd6b9267", "post": "436d834d7edd", "thread": "bcd9f96bfd29"}

    def test_new_york_is_the_vendored_prompt_under_its_pinned_hash(self):
        vendored = {"comment": prompt_v6.SYSTEM_PROMPT, "post": prompt_v6.SYSTEM_PROMPT_POST,
                    "thread": prompt_v6.SYSTEM_PROMPT_THREAD}
        self.assertEqual(set(prompt_v6.MODES), set(vendored))
        for mode, text in vendored.items():
            self.assertEqual(prompt_v6.prompt_for(mode), (text, self.HOME[mode]))
            self.assertEqual(prompt_v6.prompt_for(mode, subreddits.HOME), (text, self.HOME[mode]))
        self.assertEqual(prompt_v6.thread_prompt(), prompt_v6.prompt_for("thread"))

    def test_every_other_city_gets_its_own_prompt_with_no_new_york_left_in_it(self):
        every = prompt_v6.all_hashes()
        self.assertEqual(len(every), len(prompt_v6.MODES) * len(subreddits.SUBREDDITS))     # no two share a hash
        for mode in prompt_v6.MODES:
            home = prompt_v6.prompt_for(mode)[0]
            self.assertEqual(sorted(prompt_v6.hashes(mode).values()), sorted(subreddits.SUBREDDITS))
            for sub in subreddits.SUBREDDITS:
                if sub == subreddits.HOME:
                    continue
                with self.subTest(mode=mode, subreddit=sub):
                    text, ph = prompt_v6.prompt_for(mode, sub)
                    city = subreddits.city(sub)
                    self.assertEqual(ph, hashlib.sha256(text.encode()).hexdigest()[:12])
                    self.assertEqual(every[ph], (mode, sub))
                    for word in prompt_v6.NEW_YORK_WORDS:
                        self.assertNotIn(word, text)
                    self.assertIn(f"in a {city.name} food subreddit", text)
                    self.assertIn(f"places outside {city.area} and foreign branches", text)
                    self.assertIn(f"it is in {city.short}, and kind", text)
                    self.assertEqual(f"POST: Best noodles in {city.district}?" in text, mode == "thread")
                    # Nothing but the city changed: put New York's words back and it is New York's prompt.
                    back = text
                    for old, new in prompt_v6.CITY_TEXT:
                        back = back.replace(new.format(**city._asdict()), old)
                    self.assertEqual(back, home)

    def test_a_reworded_prompt_or_an_unknown_subreddit_fails_loudly(self):
        with self.assertRaises(ValueError) as cm:
            prompt_v6._for_city(prompt_v6.SYSTEM_PROMPT_THREAD.replace("it is in NYC", "it is in New York"),
                                subreddits.city("chicagofood"))
        self.assertIn("CITY_TEXT", str(cm.exception))
        with self.assertRaises(ValueError):
            prompt_v6.prompt_for("comment", "FoodBoston")

    def test_render_takes_the_items_subreddit_and_draws_the_same_message(self):
        row = ("Best tacos?", "Looking for PlaceAlpha", "op")
        home = prompt_v6.render("post", row)
        self.assertEqual((home[0], home[2]), prompt_v6.prompt_for("post"))
        austin = prompt_v6.render("post", row, "austinfood")
        self.assertEqual((austin[0], austin[2]), prompt_v6.prompt_for("post", "austinfood"))
        self.assertEqual(austin[1], home[1])

    def test_a_chunk_job_takes_its_threads_subreddit(self):
        import extract_v6
        import thread_chunks as T
        th = {"title": "t", "selftext": "", "comments": [
            {"comment_id": "t1_a", "parent_comment_id": None, "author": "a", "body": "PlaceAlpha", "created_utc": ""}]}
        chunk = T.Chunk("t3_x", False, ["t1_a"])
        tree = T.Tree(th["comments"])
        home = extract_v6._job(chunk, th, tree, "medium")                      # no subreddit: r/FoodNYC
        self.assertEqual((home.system, home.prompt_hash), prompt_v6.thread_prompt())
        la = extract_v6._job(chunk, dict(th, subreddit="FoodLosAngeles"), tree, "medium")
        self.assertEqual((la.system, la.prompt_hash), prompt_v6.thread_prompt("FoodLosAngeles"))
        self.assertEqual(la.user, home.user)                                   # the rendering does not depend on the city
        self.assertEqual({it.prompt_hash for it in la.items()}, {la.prompt_hash})

if __name__ == "__main__":
    unittest.main()
