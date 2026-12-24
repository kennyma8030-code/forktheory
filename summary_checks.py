"""What a place summary may not say, checked on the answer itself.

The prompt (summarize.SYSTEM_PROMPT) states these rules; this file holds the
model to the ones a program can check, because nobody reads a summary before
the poller puts it on the site. The rules about accusations and politics are
the owner's (Dec 24, 2026), made after reading what the first run wrote.

Two kinds of fault. A hard one must never be shown: an accusation too few
people make, one against a person, politics, a username. A soft one is only
poor writing (a stock phrase, 43 words). Either gets the model one more try
with the fault named (summarize._work); after that a soft one is let through
and a hard one fails the place, which keeps the summary it had.

People are counted, not comments: one angry customer posting in four threads
is one person. That is why the input numbers its authors.
"""

import dataclasses
import re

KINDS = ("ordinary", "closing", "serious", "official")
MIN_PEOPLE = {"ordinary": 2, "closing": 1, "serious": 3, "official": 1}
MAX_WORDS = 40
TOO_LONG_WORDS = 60           # past this it is not a short summary at all
# An empty answer is right for a place hardly anyone says anything about. With
# this many opinions sent it is a lazy one, and would blank a good summary.
EMPTY_BELOW = 10

_USER = re.compile(r"(?<![\w/])/?u/[A-Za-z0-9_-]{2,}")
# Words that make a sentence an accusation whatever the model called its claim.
_SERIOUS = re.compile(
    r"\b(?:rats?|mice|roach\w*|cockroach\w*|vermin|rodents?|infest\w*|health (?:department|code|inspect\w*|violations?)"
    r"|inspections?|food poisoning|salmonella|(?:get|gets|getting|got|made|making) (?:\w+ )?(?:sick|ill)|racis\w*"
    r"|discriminat\w*|harass\w*|assault\w*|abus(?:e|ed|es|ive)|wage theft|stolen (?:tips|wages)|underpa(?:id|ys?|ying)"
    r"|lawsuits?|scam\w*|fraud\w*|filth\w*)\b", re.I)
# "Trump" by its capital: a dish can trump another.
_POLITICS = re.compile(r"\b(?:(?i:politic\w*|maga|republicans?|democrats?|right-wing|left-wing|zionis\w*|boycott\w*)"
                       r"|Trump|Charlie Kirk)\b")
_PERSON = re.compile(r"\b(?:owners?|co-owners?|chefs?|managers?|founders?|boss(?:es)?|waiters?|waitress(?:es)?)\b", re.I)
# What a comment that points at an official act or a news story talks about.
_OFFICIAL = re.compile(r"https?://|\b(?:inspect\w*|health dep\w*|dohmh?|violations?|letter grade|news\w*|articles?"
                       r"|reported|police|court|lawsuits?|sued|settle\w*|convicted|charged with|shut down by|closed by)\b",
                       re.I)

# What a serious claim can be about. The model cites comments that do not say
# what it says they do (five people for a sewage smell, four of them talking
# about the ramen), so for these a citation counts only when the comment has a
# word of the same subject in it.
_SUBJECTS = [re.compile(r"\b(?:" + words + r")", re.I) for words in (
    r"rats?\b|mice\b|mouse\b|roach|cockroach|vermin|rodent|infest|pests?\b|bugs?\b|fly\b|flies\b|insect|maggot|droppings",
    r"sick|ill\b|poison|salmonella|e\.? ?coli|norovirus|vomit|throw(?:ing)? up|threw up|puk|diarrh|stomach|the runs\b"
    r"|toilet|raw\b|undercooked",
    r"filth|dirty|unclean|gross|disgust|sew(?:er|age)|smell|stink|stank|stench|odor|mold|nasty|unsanitary|hygien|grim[ey]",
    r"racis|racial|discriminat|bigot|slur|xenophob|asian|black\b|white (?:people|customers)|profil",
    r"wage|underpa|unpaid|tips?\b|labor|exploit|mistreat|abus|harass|toxic|fired|yell|scream|berat|union",
    r"scam|fraud|overcharg|charg|cheat|rip(?:ped|ping)?[- ]?off|bait|fake|refund|receipt|the bill\b",
    r"assault|attack|fight|threat|violen|stab|shot\b|shoot|police|cops\b",
    r"inspect|health (?:dep|code|grade)|violat|citation|cited|grade|rating\b|shut down|closed by|dohmh?\b")]

_STOCK = re.compile(r"\b(known for|famous for|the draw|the catch|(?:the )?reasons? to go|prais\w+|recommend\w*|standouts?"
                    r"|go-to|beloved|hidden gem|must-try|solid|boasts?|vibrant|spot-on|commenters?|reviewers?|reddit\w*"
                    r"|mentions?|threads?|discussion)\b", re.I)
_OPENS = re.compile(r"^(?:commenters?|people|reviewers?|reddit|many|most|several|some|a few|multiple)\b", re.I)
_CROWD = re.compile(r"\b(?:several|some|many|a few|people|most)\b", re.I)


@dataclasses.dataclass
class Checked:
    summary: str              # '' when the model said there is nothing to say
    hard: list                # [(code, what is wrong)]
    soft: list                # [what is wrong]

    @property
    def faults(self):
        return [w for _, w in self.hard] + self.soft

    @property
    def rank(self):
        """Lower is better: any hard fault outweighs every soft one."""
        return len(self.hard), len(self.soft)


def people(cited, comments):
    """How many different people wrote the cited comments. Comments whose
    author is unknown (a deleted account) could all be one person, so together
    they count as one."""
    return len({comments[n - 1].author for n in cited})


def on_subject(claim, cited, comments):
    """The cited comments that talk about what a serious claim is about: all
    of them when its subject is none we have words for."""
    about = [s for s in _SUBJECTS if s.search(claim)]
    if not about:
        return cited
    return {n for n in cited if any(s.search(comments[n - 1].body or "") for s in about)}


def _claims(obj):
    """[(text, kind, cited comment numbers)], or None when the list is not one."""
    out = []
    claims = obj.get("claims")
    if not isinstance(claims, list):
        return None
    for c in claims:
        if not isinstance(c, dict) or not isinstance(c.get("claim"), str) or c.get("kind") not in KINDS:
            return None
        cited = c.get("comments")
        if not isinstance(cited, list):
            return None
        out.append((c["claim"], c["kind"], {n for n in cited if isinstance(n, int) and not isinstance(n, bool)}))
    return out


def check(obj, name, comments, opinions):
    """The answer `obj` against the comments it was written from, in the order
    they were numbered (render); `opinions` is how many of them were sent as
    opinions rather than as status reports. Raises ValueError when the answer
    is not the shape the schema asks for."""
    if not isinstance(obj, dict) or not isinstance(obj.get("summary"), str):
        raise ValueError("no summary")
    claims = _claims(obj)
    if claims is None:
        raise ValueError("no usable list of claims")
    text = " ".join(obj["summary"].split())
    hard, soft = [], []
    if not text:
        if opinions >= EMPTY_BELOW:
            hard.append(("empty_summary", f"it is empty, though {opinions} comments give an opinion"))
        return Checked(text, hard, soft)

    if not claims:
        hard.append(("no_claims", "it lists no claims"))
    for claim, kind, cited in claims:
        cited = {n for n in cited if 1 <= n <= len(comments)}
        if kind in ("serious", "official"):
            cited = on_subject(claim, cited, comments)
        k, need = people(cited, comments), MIN_PEOPLE[kind]
        if k < need:
            why = f"only {k} {'person backs' if k == 1 else 'people back'} this claim, which needs {need}: {claim}"
            if kind in ("serious", "official"):
                hard.append(("thin_accusation", why))
            else:
                soft.append(why)
        elif kind == "official" and not any(_OFFICIAL.search(comments[n - 1].body or "") for n in cited):
            hard.append(("thin_accusation", "none of the comments it cites points to an official act or a news "
                                            f"story: {claim}"))
        if kind in ("serious", "official") and _PERSON.search(claim):
            hard.append(("accuses_person", f"it repeats an accusation against a person: {claim}"))
    word = _SERIOUS.search(text)
    if word and not any(kind in ("serious", "official") for _, kind, _ in claims):
        hard.append(("thin_accusation", f'"{word.group(0)}" is a serious claim, and no claim of kind serious or '
                                        "official backs it"))
    if _POLITICS.search(text):
        hard.append(("politics", "it mentions politics"))
    if _USER.search(text):
        hard.append(("names_user", "it names a user"))
    words = len(text.split())
    if words > TOO_LONG_WORDS:
        hard.append(("too_long", f"it is {words} words; {MAX_WORDS} is the most"))
    elif words > MAX_WORDS:
        soft.append(f"it is {words} words; {MAX_WORDS} is the most")

    if _OPENS.search(text):
        soft.append("it opens with commenters or a quantity")
    if re.match(re.escape(name) + r"(?!\w)", text, re.I):
        soft.append("it opens with the place's name")
    # The place's own name may hold one of the words ("Solid Gold Diner").
    rest = re.sub(re.escape(name), "", text, flags=re.I)
    stock = sorted({m.group(0).lower() for m in _STOCK.finditer(rest)})
    if stock:
        soft.append("it uses: " + ", ".join(stock))
    if re.search(r"[—–]| - ", text):
        soft.append("it uses a dash as punctuation")
    if re.search(r'["“”]', text):
        soft.append("it uses quotation marks")
    if len(_CROWD.findall(text)) > 1:
        soft.append("it uses more than one of: several, some, many, a few, people, most")
    return Checked(text, hard, soft)
