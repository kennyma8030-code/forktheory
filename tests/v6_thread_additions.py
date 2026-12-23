"""Exactly what prompts_v6/v6_thread.py adds to the round-4 thread prompt.

The vendored file is extraction-v6:eval/prompts/v6_thread.py with these
replacements applied, in order, and nothing else; tests/test_prompt_v6.py
applies them to the branch's bytes and compares. So this list is the whole
reviewable diff against what the benchmark ran:

  1. a docstring paragraph saying what production added;
  2. constants for the two additions;
  3. render_chunk takes `above` (quoted ancestor chains) and `post_item` (the
     post as item [0]), documented in its docstring;
  4. the rendering of both, between the post and the comments;
  5. [0] in the id map when the post is an item;
  6. the <post_item> section of the system prompt, after <input>. Its
     sentences are post mode's (prompts_v6/v6_comment.py SYSTEM_PROMPT_POST,
     <input>), with "here" made "for item 0". It changes the prompt hash;
  7. a reply whose parent is quoted above (outside[p]["quoted"]) says
     "(reply to u/zed, quoted above)" instead of repeating a 140-character
     stub of a comment drawn in full a few lines up;
  8. the <input> sentence on replies to comments outside the chunk, and
  9. the thread example, both saying the same: the outside comment is quoted
     above, and the reply points to it. They change the prompt hash too;
 10. MEMBER_CHARS and its use for the chunk's own comments, two entries
     placed in file order among the first five: members are cut at 6,000
     characters, quoted context still at 1,500. Rendering only, so the
     prompt hash stays d92ec8610d8c;
 11. better_than and worse_than (COMPARISONS below, applied after the rest):
     two field definitions after tags, and the two lists as the last
     properties of the thread schema. They change the prompt hash.
"""

ADDITIONS = [
    ('''module defines it.
"""
''', '''module defines it.

Production (prompts_v6/v6_thread.py) is this file plus three additions, each
marked "production addition" below and listed in tests/v6_thread_additions.py:
  * the post can be an item, "[0] POST: ...", extracted under post mode's
    rules (<post_item> in the prompt, which therefore has its own hash);
  * a chunk whose comments hang under comments outside it quotes their whole
    ancestor chains above its comments, as context lines with no number. A
    reply to a quoted comment then points to it, "(reply to u/zed, quoted
    above)", rather than repeating its first 140 characters, and the prompt's
    <input> and thread example say so;
  * the chunk's own comments are cut at 6,000 characters instead of 1,500
    (MEMBER_CHARS). Only the rendering changes, not the prompt or its hash.
"""
'''),
    ('''MAX_COMMENT_CHARS = 1500   # 0.4% of comments are longer; 700 cut 1.7%
''', '''MAX_COMMENT_CHARS = 1500   # 0.4% of comments are longer; 700 cut 1.7%
# production addition: a comment the chunk extracts from is cut at 6,000, not
# 1,500, because the tail of a long list of places was being lost (a 4,321-
# character list lost about 25 of them). Quoted context keeps the 1,500 cut.
MEMBER_CHARS = 6000
'''),
    ('''MAX_INDENT = 6             # indentation is a reading aid now; the marker carries the parent
''', '''MAX_INDENT = 6             # indentation is a reading aid now; the marker carries the parent
# production addition: the post as item [0] gets post mode's body cut, and a
# quoted ancestor the full comment cut, because both are read for what they say.
POST_ITEM_CHARS = 4000
CONTEXT_CHARS = MAX_COMMENT_CHARS
CONTEXT_HEADER = "Earlier comments in this thread, quoted as context (not in this chunk; never extract from them):"
'''),
    ('''def render_chunk(title, selftext, rows, outside=None):
''', '''def render_chunk(title, selftext, rows, outside=None, above=None, post_item=None):
'''),
    ('''      database; "[deleted]" / "[removed]" bodies are said to be deleted.
    """
    outside = outside or {}
    ordered = depth_first(rows)
    num = {r["comment_id"]: n for n, (r, _) in enumerate(ordered, start=1)}
    parts = [f"POST: {_flat(title)}"]
    body = _flat(selftext)
    if body:
        parts.append(_cut(body, SELFTEXT_LIMIT))
    parts.append("")
''', '''      database; "[deleted]" / "[removed]" bodies are said to be deleted.
      (production addition) "quoted": True when the parent is drawn in full
      in `above`, so the reply points there instead of quoting it again.
    above (production addition): context lines quoted between the post and
      the comments, [(depth, author, body, parent)] in thread order, body
      None for a deleted comment, parent what it answers ("[3]", "u/zed",
      "a deleted comment") or None for a top-level one. Unnumbered, so no
      mention can name them.
    post_item (production addition): the thread id when the post is an item
      to extract. It is numbered [0], its body is cut at POST_ITEM_CHARS, and
      the map gets {0: post_item}.
    """
    outside = outside or {}
    ordered = depth_first(rows)
    num = {r["comment_id"]: n for n, (r, _) in enumerate(ordered, start=1)}
    parts = [f"{'[0] ' if post_item else ''}POST: {_flat(title)}"]
    body = _flat(selftext)
    if body:
        parts.append(_cut(body, POST_ITEM_CHARS if post_item else SELFTEXT_LIMIT))
    parts.append("")
    if above:
        parts.append(CONTEXT_HEADER)
        for depth, author, text, parent in above:
            to = f" (reply to {parent})" if parent else ""
            line = (f"u/{author or '?'}{to}: \\"{_cut(_flat(text), CONTEXT_CHARS)}\\"" if text is not None
                    else f"(a deleted comment{', reply to ' + parent if parent else ''})")
            parts.append(f"{'  ' * min(depth, MAX_INDENT)}{line}")
        parts.append("")
'''),
    ('''                     f"u/{r.get('author') or '?'}{head}: {_cut(_flat(r.get('body')), MAX_COMMENT_CHARS)}")
''', '''                     f"u/{r.get('author') or '?'}{head}: {_cut(_flat(r.get('body')), MEMBER_CHARS)}")
'''),
    ('''    return "\\n".join(parts), {n: cid for cid, n in num.items()}
''', '''    ids = {n: cid for cid, n in num.items()}
    if post_item:
        ids[0] = post_item
    return "\\n".join(parts), ids
'''),
    ('''</input>

One object per place per comment.
''', '''</input>

<post_item>
When the post itself is numbered, "[0] POST: ...", it is an item too: extract its title and body, written by the poster, and its mentions carry "id" 0. Extract the places the post names and what the poster says about them, their own visits and verdicts included. A place the post only asks about ("is X worth it?") is a mention with opinion "none". named_in is always "comment" for item 0. A post with no number is context only.
</post_item>

One object per place per comment.
'''),
    ('''                head = " (reply to a deleted comment)"
            else:
''', '''                head = " (reply to a deleted comment)"
            elif o.get("quoted"):
                head = f" (reply to u/{o.get('author') or '?'}, quoted above)"
            else:
'''),
    ('''A reply to a comment outside this chunk quotes it: (reply to u/zed, not in this chunk: "..."). The quote is \
context only; never extract from it, but a reply that judges the quoted place is a mention of that place.''',
     '''A reply to a comment outside this chunk says so: (reply to u/zed, quoted above). That comment, and the ones \
above it, are quoted before the chunk, with no number. The quotes are context only; never extract from them, but a \
reply that judges a quoted place is a mention of that place.'''),
    ('''POST: Best noodles in Queens?

[1] u/ann:''', '''POST: Best noodles in Queens?

Earlier comments in this thread, quoted as context (not in this chunk; never extract from them):
u/zed: "Noodle Lab for knife-cut, skip the dumplings"

[1] u/ann:'''),
    ('''[5] u/cal (reply to u/zed, not in this chunk: "Noodle Lab for knife-cut, skip the dumplings"): meh''',
     '''[5] u/cal (reply to u/zed, quoted above): meh'''),
]

# Applied after ADDITIONS, to the text they leave.
COMPARISONS = [
    ('''    (MEMBER_CHARS). Only the rendering changes, not the prompt or its hash.
"""
import collections
''',
     '''    (MEMBER_CHARS). Only the rendering changes, not the prompt or its hash;
  * each mention ends with better_than and worse_than, the places it is ranked
    above and below, so head-to-heads can be counted instead of read out of
    notes. They come last so every level is already written when they are.
"""
import collections
import copy
'''),
    ('''is this file plus three additions''',
     '''is this file plus four additions'''),
    ('''MAX_INDENT = 6             # indentation''',
     '''# production addition: the fields that name the other side of a comparison. The
# levels a comparison sets are rule 5's and stay so; these only say against whom.
COMPARISON_FIELDS = """better_than  The places THIS place is said to beat, as a list of names: "A beats B", "A over B", "I prefer A to B", "skip B, go to A" give A ["B"]. A comparison of one dish or one side ("A's noodles are better than B's") counts. Only a named place, and in a reply the place it answers ("X is better" under a rec for Y: X ["Y"]). Write each name exactly as in that place's own "name". Not for "as good as", a swap for fit, a list with no order, or a place compared with a category or the whole city ("best in the city"). Ranked picks ("A, then B, then C") name only the next one down: A ["B"], B ["C"]. [] if none.
worse_than   The same comparison from the other side: the places said to beat THIS one. When A has better_than ["B"], B's mention from that comment has worse_than ["A"]. [] if none. Neither field ever changes a level, an opinion or which places are mentions."""
COMPARISON_KEYS = ("better_than", "worse_than")
MAX_INDENT = 6             # indentation'''),
    ('''"id          The bracket number of the comment.", 1)}''',
     '''"id          The bracket number of the comment.", 1).replace("</fields>", COMPARISON_FIELDS + chr(10) + "</fields>", 1)}'''),
    ('''SCHEMA = _c.SCHEMA_THREAD
''',
     '''
def _with_comparisons(schema):
    """The thread schema with the two comparison lists as each mention's last properties."""
    s = copy.deepcopy(schema)
    m = s["$defs"]["mention"]
    for k in COMPARISON_KEYS:
        m["properties"][k] = {"type": "array", "items": {"type": "string"}}
        m["required"].append(k)
    return s


SCHEMA = _with_comparisons(_c.SCHEMA_THREAD)
'''),
]


def apply(text):
    for old, new in ADDITIONS + COMPARISONS:
        if text.count(old) != 1:
            raise ValueError(f"round-4 text not found exactly once: {old[:60]!r}")
        text = text.replace(old, new)
    return text
