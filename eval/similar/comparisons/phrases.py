"""Comparisons written in the comments themselves, for the cities and comments
the ranked lists never covered.

The extraction already says which places a comment names and what it typed for
each, so names are not searched for: each one is swapped for a numbered mark
and the patterns only look at the words between two marks. That keeps "like"
from joining a place to a stray word, and needs no second name resolution.
"""

import re

MARK = "\u27e6{}\u27e7"
P = "\u27e6(\\d+)\u27e7"
_IN = r"[^.!?\n\u27e6\u27e7]"          # inside one sentence, no other place between

# (kind, pattern). The first kind that fits a pair in a comment is kept, so the
# surer readings come first.
LIKE = (r"(?:similar(?:ly)?(?: \w+){0,3} (?:to|as)|comparable to|akin to|closest (?:thing )?to|equivalent (?:of|to)|on par with|"
        r"up there with|reminds? (?:me|us)(?: \w+){0,3} of|reminiscent of|same (?:\w+ ){0,3}as|"
        r"in the (?:same )?(?:vein|league|style|spirit|class|tier|vibe)s? (?:of|as)|(?:version|cousin|sibling|dupe|clone|knock-?off) (?:of|for)|"
        r"(?:as|just|almost|nearly) (?:good|great|solid|tasty|delicious) as|"
        r"(?:is|are|was|were|kinda|kind of|sort of|a lot|a bit|much|more|less|feels|tastes?|basically|vibes?|very|just|little|something|looks?) like)")
SWAP = r"(?:(?:alternative|alternate|answer) (?:to|for)|instead of|rather than|in place of|(?:substitute|replacement|sub|stand-?in) for)"
RANK = (r"(?:(?:better|worse|superior|inferior|nicer|cheaper|closer|fresher|bigger|tastier|\w+ier|more \w+|less \w+)(?: \w+){0,4}? (?:than|to)|"
        r"\bthan\b|\bover\b|\bbeats?\b|\bbeat out\b|\bblows?\b|compared? (?:to|with)|\bprefer(?:red)?\b|(?<![-=])(?:>|&gt;)+|puts?\b.{0,20} to shame)")
PATTERNS = [
    ("like", re.compile(f"{P}(?:'s|\u2019s)?{_IN}{{0,70}}?\\b{LIKE}{_IN}{{0,25}}?{P}", re.I)),
    ("like", re.compile(rf"\bif (?:you|u|they|he|she)(?:'re|\u2019re| are)?(?: \w+)? (?:like|love|liked|loved|enjoy|enjoyed|into|fans? of)\b{_IN}{{0,20}}?{P}{_IN}{{0,80}}?{P}", re.I)),
    ("swap", re.compile(f"{P}{_IN}{{0,50}}?\\b{SWAP}{_IN}{{0,20}}?{P}", re.I)),
    ("ranked", re.compile(f"{P}(?:'s|\u2019s)?{_IN}{{0,60}}?{RANK}{_IN}{{0,25}}?{P}", re.I)),
    ("ranked", re.compile(rf"\bprefer(?:red)?\b{_IN}{{0,20}}?{P}{_IN}{{0,25}}?\b(?:to|over|than)\b{_IN}{{0,15}}?{P}", re.I)),
    ("versus", re.compile(rf"{P}\s*,?\s*(?:vs\.?|versus|v\.?|or)\s+(?:the |at )?{P}", re.I)),
    ("versus", re.compile(rf"\b(?:between|choos\w+|debating|torn|deciding|both)\b{_IN}{{0,25}}?{P}\s*(?:and|&|or|,)\s*{P}", re.I)),
    ("peers", re.compile(rf"\b(?:places?|spots?|restaurants?|joints?|somewhere|something|stuff|bars?|shops?|things) (?:\w+ )?(?:like|similar to|such as)\s+{P}\s*(?:,|and|or|/|&|, and|, or)\s*{P}", re.I)),
]
WORDS = re.compile(r"\blike|\bsimilar|\bcompar|\bakin|closest|equivalent|\bpar with|up there|remind|reminiscent|\bsame\b|version|cousin|sibling|dupe|clone|"
                   r"knock|\bas\b|alternat|instead|rather|between|choos|debat|torn|decid|\bboth\b|in place|substitut|replace|stand-?in|\bthan\b|\bover\b|beat|blow|prefer|>|&gt;|shame|\bvs|versus|\bor\b|enjoy|\bfan|\binto\b|\blove|superior|inferior", re.I)


# A reply that compares the place above it with one it names: "it's like Keens but
# cheaper". Only the first sentence that starts so is read.
_IT = r"(?:^|[.!?\n,]\s*|\b(?:it|its|it's|it\u2019s|this|that|they|they're|they\u2019re|theirs|which|place|food)\b)"
ABOVE = [
    ("like", re.compile(f"{_IT}{_IN}{{0,30}}?\\b{LIKE}{_IN}{{0,20}}?{P}", re.I)),
    ("swap", re.compile(f"{_IT}{_IN}{{0,30}}?\\b{SWAP}{_IN}{{0,15}}?{P}", re.I)),
    ("ranked", re.compile(f"{_IT}{_IN}{{0,30}}?{RANK}{_IN}{{0,20}}?{P}", re.I)),
]


def above(body, typed):
    """[(i, kind)]: the named places this reply sets against the one above it."""
    if not WORDS.search(body):
        return []
    text, out = marked(body, typed), {}
    for kind, pat in ABOVE:
        for hit in pat.finditer(text):
            out.setdefault(int(hit[1]), kind)
    return list(out.items())


def marked(body, typed):
    """The body with each typed name swapped for its mark. typed: [str]; index i
    is mark i. Longest first, so "Katz's Deli" is not cut by "Katz's"."""
    for i in sorted(range(len(typed)), key=lambda i: -len(typed[i])):
        t = typed[i]
        if len(t) < 2:
            continue
        pat = r"(?<![\w\u27e6])" + re.sub(r"\\?['\u2019]", "['\u2019]", re.escape(t)) + r"(?![\w\u27e7])"
        body = re.sub(pat, MARK.format(i), body, flags=re.I)
    return body


def found(body, typed):
    """[(i, j, kind)] for the pairs of typed names this body compares."""
    if len(typed) < 2 or not WORDS.search(body):
        return []
    text, out = marked(body, typed), {}
    for kind, pat in PATTERNS:
        # Overlapping: in "A over B over C" the second pair starts inside the first.
        at = 0
        while (hit := pat.search(text, at)):
            i, j = int(hit[1]), int(hit[2])
            if i != j:
                out.setdefault((min(i, j), max(i, j)), kind)
            at = hit.start() + 1
    return [(i, j, k) for (i, j), k in out.items()]


_SEP = r"\s*(?:,\s*(?:or|and)\b|,|/|&|\+|\bor\b|\band\b)\s*(?:the |at |maybe )?"
RUN = re.compile(rf"{P}(?:{_SEP}{P}){{1,5}}", re.I)


def runs(body, typed):
    """[(i, j, kind)] for places set side by side in one run: 'either' for a
    choice ("A, B or C", "A/B"), 'together' for two or three joined by "and".
    A longer list with "and" is a round-up of the city and is left out."""
    if len(typed) < 2:
        return []
    out = {}
    for hit in RUN.finditer(marked(body, typed)):
        ids = list(dict.fromkeys(int(x) for x in re.findall(P, hit[0])))
        gaps = re.sub(P, " ", hit[0]).lower()
        kind = "either" if re.search(r"\bor\b", gaps) or ("/" in gaps and "," not in gaps) else "together" if len(ids) <= 3 else None
        if kind:
            for n, i in enumerate(ids):
                for j in ids[n + 1:]:
                    out.setdefault((min(i, j), max(i, j)), kind)
    return [(i, j, k) for (i, j), k in out.items()]
