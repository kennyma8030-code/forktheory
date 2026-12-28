"""Reading a search without a model: what is wanted, what is ruled out, and
which words are left for the comments to match.

    "date night in the ev, not italian"   ->  area East Village, not Italian, "date night"
    "like lucali but in queens"           ->  similar to Lucali, area Queens
    "vietnamise under $20 near penn"      ->  Vietnamese, near Penn Station, not known to be dear

In three passes. The words become units, longest phrase first: a cuisine, an
area, a diet, a price, a time, a named place, a tag or a dish, or a cue such
as "not" or "like" (_units). A word nothing knows is looked at again as a
misspelling (Speller). Then each cue takes what follows it (or stands before
it), and the units become filters, exclusions and words (read).

It is code and lists instead of a model because it answers in a few
milliseconds, for nothing, in the first answer the visitor sees. What it does
not understand it leaves in the text, where matching by meaning still finds
it; it never guesses a filter. Everything about one city comes in with
Lexicon, so nothing here touches the database.
"""

import collections
import dataclasses
import datetime
import functools
import logging
import os
import re
from dataclasses import dataclass, field

from . import lexicon

log = logging.getLogger("uvicorn.error")

HERE = os.path.dirname(os.path.abspath(__file__))


@functools.lru_cache(1)
def common_words():
    """The words every city's comments use all the time (three thousand of
    them). A place called "Home" or "Local" is not what a sentence with that
    word in it is about, and none of these is a misspelling."""
    with open(os.path.join(HERE, "data", "common_words.txt"), encoding="utf-8") as f:
        return frozenset(f.read().split())


@functools.lru_cache(1)
def spelled_words():
    """Rarer words that are spelled as they should be. "carbs" is one edit
    away from "crabs" and must not become them."""
    with open(os.path.join(HERE, "data", "spelled_words.txt"), encoding="utf-8") as f:
        return frozenset(f.read().split())


# Said around a wish and never the wish. Left out of the text to match.
CHATTER = frozenset("""
    a an the of in on at for to with and or is are was were be am do does did can could should would will i im ive id me my we us our
    you your they them it its that thats this these those there theres here any some something somewhere anything anywhere where whats what
    which who how best good great top favorite favourite favorites restaurant restaurants place places spot spots joint joints food eat eats eating
    nyc ny la sf atx chi chicago austin denver toronto want wanting need needing looking look find recommend recommendation recommendations rec recs
    suggestion suggestions suggest please thanks help go going get getting got really very just also around near nearby about from by as if
    then than too so but decent nice amazing solid better worth ideas idea know anyone ask asking friend
    option options serve serves serving have has having kind kinda sort type style like options city town new york los angeles san diego
    ever most more maybe probably actually still first time trying try tried love loved craving feel feeling tonight today tomorrow
    open been gone bunch times basically only both each other another else ones one thing things stuff located area neighborhood
""".split())
# The same in Spanish, for a query with one of the first few in it.
SPANISH = frozenset("donde hay busco quiero mejores comida".split())
SPANISH_CHATTER = SPANISH | frozenset("mejor buenos buenas bueno buena un una los las el en de para con y que cerca puedo comer lugar restaurante restaurantes".split())
# The few of them that do mean something next to a dish or a mood, kept when the text is put together again.
_KEEP_INSIDE = frozenset("for to with and of the in on a".split())

NOT = ("other than", "anything but", "anywhere but", "everywhere but", "everything but", "everything except", "apart from", "aside from",
       "sick of", "tired of", "bored of", "burnt out on", "burned out on", "over it with", "instead of", "rather than", "but not", "not a fan of",
       "dont want", "do not want", "never again", "neither", "had enough of", "had enough", "enough", "away from", "refuse to", "without going all the way", "without going", "without driving", "without leaving",
       "without going to", "didnt like", "didnt love", "wasnt a fan of", "instead of going to", "dont do", "dont like", "do not like", "doesnt do", "cant do", "cant stand", "dont need", "not into", "not in the mood for", "no more",
       "thats not", "that isnt", "that arent", "that is not", "that are not", "which isnt", "isnt", "arent", "not", "no", "non", "without", "except for", "except", "excluding",
       "minus", "skip", "skipping", "avoid", "avoiding", "besides", "beside", "hate", "hates", "never", "nothing", "less", "w o", "sans",
       "ive been to", "weve been to", "been to", "already tried", "already been to", "already did", "ive done", "weve done", "ive tried", "weve tried")
# These rule out an area and nothing else: "outside seating" is a wish.
NOT_AREA = ("outside of", "outside", "out of", "not in", "not near")
NOT_REALLY = ("not just", "not only", "not sure", "why not", "no idea", "no clue", "no matter", "not necessarily", "no preference", "whether or not", "or not",
              "no problem", "not bad", "no frills", "no nonsense", "no joke")
LIKE_BEFORE = ("similar to", "something like", "anything like", "places like", "place like", "restaurants like", "spots like", "somewhere like", "just like",
               "as good as", "alternative to", "alternatives to", "in the style of", "reminds me of", "comparable to", "cheaper than", "better than", "closest thing to",
               "same vibe as", "same vibes as", "vibe of", "version of", "versions of", "take on", "dupe for", "dupes for", "dupe of", "reminds you of", "remind me of",
               "answer to", "in the vein of", "along the lines of", "if i like", "if i love", "if i loved", "if you like", "if you love", "i love", "i loved", "we love", "we loved", "loved", "love",
               "fans of", "fan of", "the next", "like")
LIKE_AFTER = ("type", "kind of place", "like place", "like places", "lookalike", "alternatives", "alternative", "vibes", "vibe", "style", "type place", "type of place", "esque", "dupe", "dupes", "clone", "substitute", "equivalent",
              "similar", "energy", "but", "without the")
NEAR = ("within walking distance of", "walking distance from", "walking distance to", "walking distance of", "walk from", "walk to", "close to", "next to", "right by", "nearby",
        "near to", "near", "around", "by", "up by", "over by", "before a show at", "before a game at")

DAYNAMES = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
            "mondays": 0, "tuesdays": 1, "wednesdays": 2, "thursdays": 3, "fridays": 4, "saturdays": 5, "sundays": 6,
            "mon": 0, "sat": 5, "tues": 1, "tue": 1, "weds": 2, "thurs": 3, "thu": 3, "fri": 4, "sun": 6}
# A stretch of the day by the hour a place has to be open at.
PARTS = {"breakfast": "09:00", "brunch": "11:30", "lunch": "12:30", "dinner": "19:00", "supper": "19:00", "late": "23:30"}
LATE = ("late night", "latenight", "open late", "late nite", "after midnight", "past midnight", "open past midnight", "after hours", "late dinner",
        "after a show", "late at night", "open super late", "open really late", "late", "midnight")
NOW = ("open now", "open right now", "right now", "currently open", "open rn", "still open", "open at this hour")
ROUND_THE_CLOCK = ("24 hours", "24 hour", "24 7", "24hr", "24hrs", "24 hr", "24 hrs", "all night", "open all night", "around the clock")

# Slang and short forms, and what the comments call it.
SAYS = {
    "margs": "margaritas", "marg": "margaritas", "apps": "appetizers", "bev": "drinks", "bevs": "drinks", "rez": "reservation", "brekkie": "breakfast",
    "brekky": "breakfast", "sammies": "sandwiches", "sammie": "sandwich", "sammy": "sandwich", "za": "pizza", "xlb": "soup dumplings", "bec": "bacon egg and cheese",
}
ASKED = {said: wish for wish, (ways, _) in lexicon.WISHES.items() for said in ways}
YEARS = re.compile(r"^(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten) (?:year|yr|month) olds?$")
GROUP = re.compile(r"^(?:group|party|table|crew|dinner|birthday|us|family) (?:of|for) (\d+|six|seven|eight|nine|ten|twelve|a dozen)$"
                   r"|^(?:for )?(\d+|five|six|seven|eight|nine|ten|twelve|a dozen) (?:people|of us|ppl|person|adults|guests)$")
NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "a dozen": 12}

# What someone would pay for a whole dinner or a dish, as the dearest tier
# that can still answer. The tier is a usual main dish: $ under about 15.   TUNE
def tier_for(amount):
    return 1 if amount < 15 else 2 if amount <= 35 else 3 if amount <= 80 else 4


@dataclass
class Unit:
    text: str                     # the words as they will be matched
    kind: str
    value: object = None
    raw: str = ""                 # the words as typed, folded
    used: bool = False


@dataclass
class Reading:
    include: list = field(default_factory=list)      # (kind, label, keys)
    exclude: list = field(default_factory=list)
    maybe: list = field(default_factory=list)        # filters on thin facts: used where enough places are left
    text: str = ""
    terms: list = field(default_factory=list)        # the wishes inside text, each as the tags and dishes that say it
    similar: str = None                              # an entity key
    place: str = None                                # an entity key
    also: str = None                                 # a place of just this name, listed first, where the words are also a wish
    tell: list = field(default_factory=list)         # for each thing asked for, the places somebody says it of
    unlike: frozenset = frozenset()                  # left out of the places like another, being of another kind or price
    against: list = field(default_factory=list)      # what speaks against a place here (lexicon.AGAINST)
    ignored: list = field(default_factory=list)
    fixed: list = field(default_factory=list)        # (typed, read as)
    unknown: list = field(default_factory=list)      # words nothing knew
    no_data: list = field(default_factory=list)
    notes: list = field(default_factory=list)        # what the page says about a filter on a thin fact


# --- spelling -----------------------------------------------------------------

def skeleton(word):
    """A word without what people get wrong: vowels after the first letter,
    doubled letters and an h that is not heard. "carribean" and "caribbean"
    are one, as are "omikase" and "omakase"."""
    w = word.replace("ph", "f").replace("gh", "g").replace("ck", "k").replace("c", "k").replace("z", "s").replace("y", "i")
    out = w[:1]
    for ch in w[1:]:
        if ch not in "aeiouh" and ch != out[-1:]:
            out += ch
    return out


def distance(a, b, most):
    """Edits between two words, a swap of neighbours counting as one; `most`
    + 1 for anything beyond it."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before, row = None, list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            new[j] = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y))
            if before and i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                new[j] = min(new[j], before[j - 2] + 1)
        if min(new) > most:
            return most + 1
        before, row = row, new
    return row[-1]


class Speller:
    """The nearest known word to a misspelled one, by how often it is used."""

    def __init__(self, uses):
        self.uses = uses
        self.bones = collections.defaultdict(list)
        self.first = collections.defaultdict(list)
        for w in uses:
            if len(w) >= 4:
                self.bones[skeleton(w)].append(w)
                self.first[w[0]].append((w, self._mask(w)))

    @staticmethod
    def _mask(w):
        m = 0
        for ch in w:
            m |= 1 << (ord(ch) & 31)
        return m

    def fix(self, word):
        """The word meant, or None. A word under four letters is left alone,
        and so is one with a digit: too much is one edit away from it."""
        n = len(word)
        if n < 4 or not word.isalpha():
            return None
        best = None
        for w in self.bones.get(skeleton(word), ()):
            d = distance(word, w, 3)
            if 0 < d <= 3:
                # The same bones allow for more slips than a mere likeness does.
                rank = (d - 1.5 - (d == 2 and n >= 6 and self.uses[w] >= 200), -self.uses[w])
                if best is None or rank < best[0]:
                    best = (rank, w)
        if best and n < 7 and best[0][0] > 0 and self.uses[best[1]] < 100:
            best = None                      # two slips in a short word make another word
        most, mask = (1 if n < 7 else 2), self._mask(word)
        for w, m in self.first.get(word[0], ()):
            if abs(len(w) - n) <= most and (mask ^ m).bit_count() <= 2 * most:
                d = distance(word, w, most)
                if 0 < d <= most:
                    rank = (d, -self.uses[w])
                    if best is None or rank < best[0]:
                        best = (rank, w)
        return best[1] if best else None


# Chatter that can still be an area of its own city.
CITY_WORDS = frozenset(("los angeles", "san diego", "new york", "austin", "denver", "chicago", "toronto"))


OWN_NAME = {"FoodNYC": ("new york", "new york city"), "FoodLosAngeles": ("los angeles",), "FoodSanDiego": ("san diego",), "chicagofood": ("chicago",),
            "FoodToronto": ("toronto",), "austinfood": ("austin", "tx", "texas"), "denverfood": ("denver", "colorado")}
_DIRECTIONS = frozenset("north south east west northwest northeast southwest southeast king lake lincoln brighton".split())
_SHORT = {"hts": ("heights",), "ht": ("heights",), "pk": ("park",), "prk": ("park",), "sq": ("square",), "st": ("street",), "street": ("st",), "av": ("ave", "avenue"),
          "ave": ("avenue",), "blvd": ("boulevard",), "bch": ("beach",), "natl": ("national",), "vlg": ("village",), "vill": ("village",), "hbr": ("harbor",),
          "dt": ("downtown",), "dtown": ("downtown",), "w": ("west",), "e": ("east",), "n": ("north", "and"), "s": ("south",), "eg": ("eglinton",), "cntr": ("center",),
          "ctr": ("center",), "twp": ("township",), "mt": ("mount",), "ft": ("fort",)}
_ROADS = frozenset("st street ave avenue rd road blvd boulevard station area neighborhood district".split())
AREA_KNOWN = 3               # TUNE: places an area on a list of areas has to have
AREA_SAID = 8                # TUNE: and one only commenters name


class Lexicon:
    """One city's words in the shape read() looks them up in. Made once from
    the vocabulary (search.Vocabulary) and its Meaning."""

    def __init__(self, vocab, meaning):
        from .search import name_key
        # Its words without the way back to this: a circle would stay in
        # memory after the city's words are let go of (searchpack.kept).
        self.vocab, self.m, self.name_key = dataclasses.replace(vocab, reader=None), meaning, name_key
        self.diets = {w: name for name, (said, _, _) in lexicon.DIETS.items() for w in said}
        uses = collections.Counter()
        for kind in ("tag", "dish"):
            for f, t in vocab.terms[kind].items():
                for w in f.split():
                    uses[w] += t.n
        for phrase, name in meaning.cuisine_words.items():
            for w in phrase.split():
                uses[w] += 50 + len(meaning.cuisines[name])
        for words in (meaning.area_words, self.diets, ASKED):
            for phrase in words:
                for w in phrase.split():
                    uses[w] += 50
        self.names = collections.defaultdict(int)        # the words of the places' names, for fixing one
        for spelling, key in vocab.names.items():
            n = meaning.people.get(key, 0)
            if n >= 10:
                for w in spelling.split():
                    self.names[w] = max(self.names[w], n)
        self.known = uses
        self.speller = Speller(uses)
        self.name_speller = Speller(self.names)
        self.starts = collections.defaultdict(list)      # the first word of the well-known names
        for spelling, key in vocab.names.items():
            if meaning.people.get(key, 0) >= 10:
                self.starts[spelling.split()[0]].append(spelling)

        # An area nobody would type: a word that is mostly a tag ("rooftop"),
        # one that begins as a turn of phrase ("in the valley"), a place or two.
        # "10th" in "our 10th anniversary" is no street.
        self.areas = {}
        for f, area in meaning.area_words.items():
            keys, words = meaning.areas[area], f.split()
            t = self.term(f)
            if len(keys) < (AREA_KNOWN if meaning.area_label[area] != area else AREA_SAID) or words[0] in _EDGE or re.fullmatch(r"\d+(st|nd|rd|th)?", f) \
                    or all(w in CHATTER for w in words) and f not in CITY_WORDS:
                continue
            if t is not None and t.kind == "tag" and t.n > len(keys):
                continue
            # "north of 183", "king" in a name: said of places, and no area.
            if f in _DIRECTIONS and meaning.area_label[area] == area:
                continue
            # The city's own name says nothing: the whole index is about it.
            if f in OWN_NAME.get(vocab.sub, ()):
                continue
            self.areas[f] = area

    def loose_name(self, f):
        """The well-known place somebody means by the beginning of its name
        ("als" for Al's Beef), where the words around say it is a place."""
        key = self.vocab.names.get(self.name_key(f))
        if key is not None and self.people(key) >= 10:
            return key
        words = f.split()
        if not words or f in common_words() and len(words) == 1:
            return None
        found = sorted(((self.people(k), k) for s, k in ((s, self.vocab.names[s]) for s in self.starts.get(words[0], ())) if s.startswith(f + " ")), reverse=True)
        if not found or found[0][0] < 40:
            return None
        family = self.family(found[0][1])
        return found[0][1] if found[0][0] >= 3 * next((n for n, k in found if k not in family), 0) else None

    def area(self, words):
        """The area a run of words is, short forms written out ("boyle hts",
        "queen w", "yonge n eg", "lincoln pk"), or None."""
        f = " ".join(words)
        if f in self.areas:
            return self.m.area_words[f]
        if len(words) == 1 and f not in _SHORT:
            return None
        # "steinway st", "manor rd", "warden station"
        if len(words) > 1 and words[-1] in _ROADS and len(words[0]) > 3 and " ".join(words[:-1]) in self.areas:
            return self.m.area_words[" ".join(words[:-1])]
        ways = [()]
        for i, w in enumerate(words):
            ways = [way + (long,) for way in ways for long in ((w, *_SHORT[w]) if w in _SHORT and (i or w not in ("w", "n", "s", "e")) else (w,))]
        for way in ways[1:]:
            full = " ".join(way)
            if full in self.areas:
                return self.m.area_words[full]
        return None

    def term(self, phrase):
        first, _, rest = phrase.partition(" ")
        if first in ("the", "best", "good") and rest in self.m.cuisine_words:
            return None              # "skip the italian" is no sandwich of that name
        return self.vocab.lookup(phrase, ("tag", "dish"))

    def people(self, key):
        return self.m.people.get(key, 0)

    def family(self, key):
        """A place with its branches and misspelled doubles: "ichiran",
        "ichiran bushwick", "ichrian". Whoever rules out one of them, or asks
        for something like it, wants none of them."""
        own = self.name_key(key)
        words, most = own.split(), max(5, self.people(key) // 10)
        telling = len(words) > 1 or len(own) >= 5 and own not in common_words()
        mask, slips, out = Speller._mask(own), 1 if len(own) < 8 else 2, {key}
        for spelling, k in self.vocab.names.items():
            if own in spelling:
                have = spelling.split()
                if spelling.startswith(own + " ") or telling and all(w in have for w in words):
                    out.add(k)
            elif (spelling[0] == own[0] and abs(len(spelling) - len(own)) <= slips and len(own) >= 5 and self.people(k) <= most
                  and (Speller._mask(spelling) ^ mask).bit_count() <= 2 * slips and distance(own, spelling, slips) <= slips):
                out.add(k)
        return frozenset(out)


# --- units --------------------------------------------------------------------

_PIECE = re.compile(r"\$+\d[\d,.]*k?|\d+(?:[.,]\d+)?\s?\$|\$+|\d{1,2}(?::\d\d)?\s?(?:am|pm)\b|\d+(?:st|nd|rd|th)\b|\d+(?!\w)|\w*\d\w*|[^\W\d_]+(?:['’`][^\W\d_]+)*|[,;.!?()/&+<>-]")


def _pieces(query):
    from .search import fold
    q = re.sub(r"\bw/o(?:ut)?\b", " without ", query.lower()).replace("w/", " with ").replace("&", " and ")
    q = re.sub(r"(?<=\w)-(?=\w)", " ", q)
    q = re.sub(r"(?<=\d)['’](?=s\b)", "", q)              # "cafe 50's"
    q = _plain_talk(_plain_money(q))
    # "serves food til 2", "past 11": an hour of the night.
    q = re.sub(r"\b(?:til|till|until|past|after)\s+(1[0-2]|[1-4])\b(?!\s*(?::|am|pm|min|hour|day|year|people|drinks|weeks))",
               lambda m: f" {m[1]}{'pm' if m[1] in ('10', '11') else 'am'} ", q)
    out = []
    for p in _PIECE.findall(q):
        if p in ",;.!?()/+<>-":
            out.append(p)
        elif "$" in p or re.fullmatch(r"\d{1,2}(?::\d\d)?\s?(?:am|pm)", p):
            out.append(p.replace(" ", ""))
        else:
            out += fold(p).split()
    return out


_BREAK = frozenset(",;.!?()/+-<>")
_DAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
# What is told on the way to a wish, as the plain cue it stands for.
_TALK = [(re.compile(a), b) for a, b in (
    # What they just had: "but we did mexican last night", "we had thai monday".
    (rf"\b(?:did|had|ate) (?!(?:a|an|some|to|dinner|lunch|brunch|drinks|food|plans|it|the best) )((?:[\w']+ ){{1,4}})(?:last (?:night|week|time)|yesterday|already|the other day|earlier|twice|all week|this week|(?:on )?{_DAY})\b", r" , not \1 , "),
    (r"\b(?:were|was|are) (?:gonna|going to) (?:do|get|have) (\w+)\b(?=.*\b(?:but|scrap|instead)\b)", r" , not \1 , "),
    (r"\balready know(?: all)?(?: about)?\b|\bknow all about\b", " not "),
    (r"\bbeen to (?:every|all the|most) (\w+) (?:place|spot|joint|restaurant)s? (?:on|in|around)\b", r" \1 not in "),
    (r"\b(?:do not|don'?t) (?:even )?(?:send me to|send me|tell me|say|suggest|recommend|mention|give me|bother with)\b", " not "),
    (r"\b(?:we'?re|i'?m|we are|i am) (?:so |kinda |kind of )?over (?=the |\w+ (?:food|places))", " not "),
    # Where they come from is no wish.
    (r"\b(?:visiting|coming|in town|moved here|moved|flying in|flying|flew in|driving in|driving back|here) (?:\w+ )?from (?:new |san |los |st )?\w+", " "),
    (r"\b(?:sorry|oops|no|wait|actually)[ ,]*i mean[t]?\b|\bi meant\b|\bscratch that\b|\bmake that\b|\bno wait\b|\bactually wait\b", " , correcting , "),
    (r"\bnot (?:too |so |very |that |all that )?far from\b", " near "),
    (r"\b(?:have ?n[o']?t|haven'?t|have not|havent|never|(?:can'?t|cannot|cant) (?:seem to )?(?:find|get)|yet to (?:find|have)|struggling to find) (?:(?:really |ever |yet )*(?:had|found|tried|eaten|been able to find|come across) )?(?:any |an? )?(?:truly |really )?(?:good|great|decent|proper|solid|real)\b", " "),
    # "no brisket snobbery" has nothing against brisket.
    (r"\b(?:no|without|minus|zero) (?:the )?(?:\w+ )?(?:snobbery|snobs|snobbishness|attitude|pretension|pretense|pretentiousness)\b", " unpretentious "),
    (r"\b(?:an? |single |one |just a )*slices? of (?:cheese )?pizza\b", " pizza by the slice "),
    (r"\bwithout (?:the|all the|any|so many) (?=(?:tourists?|crowds?|noise|wait|lines?|long lines?|long wait|attitude|hype|dress code|kids|influencers)\b)", " not "),
    # A portion of something else is no pizza.
    (r"\b(?:an? |single |one |just a )*slices? of (?!pizza|pepperoni|cheese pizza|sicilian|margherita|grandma)(?=\w)", " "),
    (r"\b(\d{1,2}) in the morning\b", r"\1am"), (r"\b(\d{1,2}) (?:in the (?:evening|afternoon)|at night)\b", r"\1pm"),
    (r"\bni(?:te|ght) owls?\b", " late night "), (r"\bstn\b", "station"),
)]
_EVENING = re.compile(r"\b(?:at|around|by|about) ([5-9])(?:ish)?\b(?!\s*(?::|am\b|pm\b|\d|%|\$|people|ppl|of us|min|mile|block|star|dollars|bucks|and|or|east|west|n\b|s\b|e\b|w\b|adults|kids))|\b([5-9])ish\b")


def _plain_talk(q):
    q = q.replace("’", "'")
    for cue, plain in _TALK:
        q = cue.sub(plain, q)
    # "we eat at 5" is the evening, unless it is about breakfast.
    if not re.search(r"\b(?:morning|breakfast|am)\b", q):
        q = _EVENING.sub(lambda m: f" {m[1] or m[2]}pm ", q)
    return q


_COUNTS = {"five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "twenty five": 25, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
           "seventy": 70, "eighty": 80, "ninety": 90, "a hundred": 100, "one hundred": 100, "hundred": 100, "two hundred": 200}
_COUNT = "|".join(sorted(_COUNTS, key=len, reverse=True))
_COIN = r"(?:bucks?|dollars?|usd|cad)"
_EACH = r"(?:each|pp|p/p|per person|per head|a person|a head|a plate|apiece|per)"
_SOME = r"(?:about|around|roughly|approx|like|~)"
_BELOW = r"(?:under|below|less than|sub|up to|max|no more than|at most|cheaper than)"
_FOR_TWO = r"(?:all in )?for (?:the )?(?:two|2|both)(?: of us| people)?"


def _plain_money(q):
    """Every way of naming a sum as "$30" a person, the way _money reads it:
    "thirty a head", "sub 100", "25pp", "40ish each", "150 for the two of us"."""
    if not re.search(rf"\d|\b(?:{_COUNT})\b", q):
        return q
    q = re.sub(rf"\b({_COUNT})(?=\s*(?:{_COIN}|{_EACH})\b)", lambda m: str(_COUNTS[m[1]]), q)
    # "4 people for 50 bucks"
    q = re.sub(rf"\b(\d{{1,2}}) (?:people|ppl|of us|friends|adults) for \$?(\d+)\b(?!\s*(?:min|hour|day|night))",
               lambda m: f" ${int(m[2]) // max(1, int(m[1]))} " if int(m[2]) >= 3 * int(m[1]) else m[0], q)
    q = re.sub(rf"\b({_BELOW}\s+)({_COUNT})\b(?!\s+(?:min|people|year|mile|block))",
               lambda m: m[1] + str(_COUNTS[m[2]]) if _COUNTS[m[2]] >= 15 else m[0], q)       # "two kids under five"
    q = re.sub(rf"{_SOME}?\s*\$?\b(\d+)(?:ish)?\s*{_COIN}?\s+{_FOR_TWO}\b", lambda m: f" ${int(m[1]) // 2} ", q)
    q = re.sub(rf"(?:{_SOME}\s*)?\$?\b(\d+)(?:ish)?\s*{_COIN}?\s*{_EACH}\b", r" $\1 ", q)
    q = re.sub(rf"(?:{_SOME}\s*)?\b(\d+)(?:ish)?\s*{_COIN}\b", r" $\1 ", q)
    q = re.sub(r"(?<!\$)\b([1-9]\d|[1-3]\d\d)ish\b(?!\s*(?:people|ppl|min|of us|year|mile))", r" $\1 ", q)
    return re.sub(r"\b(?:sub|up to|max)\s+\$?(\d+)\b(?!\s*(?:min|people|ppl|person|mile|block|of us))", r" under $\1 ", q)


def _clock(p):
    m = re.fullmatch(r"(\d{1,2})(?::(\d\d))?(am|pm)", p)
    if not m or not 1 <= int(m[1]) <= 12:
        return None
    return f"{int(m[1]) % 12 + (12 if m[3] == 'pm' else 0):02}:{m[2] or '00'}"


_PHRASES = {}
for _kind, _list in (("correct", ("correcting",)), ("notreally", NOT_REALLY), ("not_area", NOT_AREA), ("not", NOT), ("like", LIKE_BEFORE), ("liked", LIKE_AFTER), ("near", NEAR),
                     ("now", NOW), ("clock", ROUND_THE_CLOCK), ("late", LATE), ("cheap", lexicon.CHEAP), ("mid", lexicon.MID), ("dear", lexicon.DEAR), ("says", SAYS), ("wish", ASKED)):
    for _p in _list:
        _PHRASES.setdefault(_p, []).append(_kind)
LONGEST = 5
# What stands before an amount and belongs to it.
_UNDER = frozenset("under below less than max up to no not more without spending paying around about for over < at half".split())


def _money(pieces, i):
    """A price typed as money at `pieces[i]`: (unit, how many pieces)."""
    p = pieces[i]
    if re.fullmatch(r"\$+", p):
        kind = ("cheap", "mid", "dear", "dear")[min(len(p), 4) - 1]
        return Unit("", kind, raw=p), 1
    amount = None
    if "$" in p:
        # "$20..." and "$1.2.3" are typed too: the first number in it counts.
        n = re.search(r"\d+(?:\.\d+)?", p.replace(",", ""), re.ASCII)
        amount = float(n[0]) * (1000 if p.endswith("k") else 1) if n else 0
    elif p.isdigit() and i:
        after = pieces[i + 1] if i + 1 < len(pieces) else ""
        if after in ("bucks", "dollars", "usd", "cad", "each", "pp", "per") or (pieces[i - 1] in ("under", "below", "<", "than") and 5 <= int(p) <= 1000
                                                                             and after not in ("minutes", "min", "mins", "people", "miles", "am", "pm")):
            amount = float(p) if p.isascii() else None
    if not amount:
        return None
    n = 1
    while i + n < len(pieces) and pieces[i + n] in ("bucks", "dollars", "usd", "cad", "each", "pp", "per", "a", "person", "head", "max", "or", "less", "tops", "plate", "all", "in"):
        n += 1
    while n > 1 and pieces[i + n - 1] in ("a", "or", "in", "all", "per"):
        n -= 1
    return Unit("", "amount", amount, raw=p), n


# Said of what is wanted. "best pizza" is a wish, whatever Best Pizza thinks.
_PRAISE = frozenset("best good great top favorite favourite nice amazing decent solid better".split())


def _praised(words, lx):
    """Whether these words are praise and then a cuisine, an area or a dish."""
    n = next((i for i, w in enumerate(words) if w not in _PRAISE and w != "the"), len(words))
    rest = " ".join(words[n:])
    return bool(_PRAISE.intersection(words[:n])) and not all(w in CHATTER for w in words[n:]) and (_is_wish(rest, lx) or lx.term(rest) is not None)


def _name_at(words, lx, alone):
    """The entity key a run of words names, or None. Alone the whole query
    is the name; inside a sentence it must be one that could be nothing else."""
    spelled = lx.name_key(" ".join(words))
    key = lx.vocab.names.get(spelled)
    if key is None and len(spelled) > 4 and spelled.endswith("s"):
        # "pai's food", "found oysters"
        key = lx.vocab.names.get(spelled[:-1])
        if key is not None and (lx.people(key) < REAL or spelled in lx.known or spelled in common_words()):
            key = None
        spelled = spelled[:-1]
    if key is None or not alone and _praised(words, lx):
        return None
    n = lx.people(key)
    if alone:
        return key
    strange = [w for w in spelled.split() if w not in common_words() and w not in lx.known]
    if strange:
        # "a peaceful spot" is not after the place called Peaceful.
        if len(words) == 1 and spelled in spelled_words() and n < 40:
            return None
        return key if n >= (3 if len(words) > 1 else 10) else None
    # "near raoul's" is said of its neighbours and makes no common word of it.
    # A place's whole name does, or one that is hardly said of anything else.
    if len(words) == 1 and spelled not in common_words() and spelled not in lx.areas and lx.term(spelled) is None \
            and n >= max(100, 2 * lx.known[spelled]) and \
            (key == spelled or n >= 250 and (lx.known[spelled] <= 15 or key.startswith(spelled + " ") and n >= 10 * lx.known[spelled])):
        return key
    # Every word is an ordinary one ("breakfast republic", "the butchers daughter"): only a name many use, and never one that is a dish.
    return key if len(words) > 1 and n >= 40 and lx.term(spelled) is None else None


def _units(pieces, lx):
    units, i = [], 0
    while i < len(pieces):
        p = pieces[i]
        if p.startswith("non") and p[3:] in lx.m.cuisine_words:
            units += [Unit("non", "not", raw="non"), Unit(p[3:], "cuisine", lx.m.cuisine_words[p[3:]], raw=p[3:])]
            i += 1
            continue
        if p in _BREAK and p != "<":
            units.append(Unit(p, "break", raw=p))
            i += 1
            continue
        got = _money(pieces, i)
        if got:
            units.append(got[0])
            i += got[1]
            continue
        at = _clock(p)
        if at:
            units.append(Unit("", "at", at, raw=p))
            i += 1
            continue
        run = []
        for q in pieces[i:i + LONGEST]:
            if q in _BREAK or "$" in q:
                break
            run.append(q)
        for size in range(len(run), 0, -1):
            u = _unit(run[:size], lx)
            if u:
                units.append(u)
                i += size
                break
        else:
            units.append(_lone(p, lx))
            i += 1
    return units


# A name does not begin or end with these; the words around it do.
_EDGE = frozenset("and or in at on to for with a of near by from is".split())


def _two_wishes(words, m):
    """"old school steakhouse" is a tag of its own and still a mood and a
    cuisine: read as one it would lose every steakhouse called only that."""
    return any(" ".join(words[:i]) in _PHRASES and " ".join(words[i:]) in m.cuisine_words for i in range(1, len(words)))


def _unit(words, lx):
    """One phrase as the unit it is, or None where only shorter ones fit."""
    f = " ".join(words)
    kinds = _PHRASES.get(f)
    m = lx.m
    if kinds:
        kind = kinds[0]
        if kind == "says":
            t = lx.term(SAYS[f])
            return Unit(SAYS[f], "text", t and (t.kind, t.label), raw=f)
        if kind == "wish":
            if f in lx.areas and m.area_label[lx.areas[f]] != lx.areas[f]:
                return Unit(f, "area", lx.areas[f], raw=f)      # Toronto's Waterfront
            return Unit(f, "wish", ASKED[f], raw=f)
        return Unit(f, kind, raw=f)
    if YEARS.match(f):
        return Unit(f, "wish", "kid friendly", raw=f)
    g = GROUP.match(f)
    if g:
        n = next(x for x in g.groups() if x)
        n = int(n) if n.isdigit() else NUMBERS[n]
        return Unit(f, "wish", "big group", raw=f) if n >= 6 else Unit("", "skip", raw=f)
    key = None
    if words[0] not in _EDGE and words[-1] not in _EDGE:
        key = _name_at(words, lx, False)
    area = lx.area(words)
    if area:
        return Unit(f, "area", area, raw=f)
    if key is not None and len(words) > 1:
        return Unit(f, "name", key, raw=f)
    if f in lx.diets:
        return Unit(f, "diet", lx.diets[f], raw=f)
    if f in m.cuisine_words:
        return Unit(f, "cuisine", m.cuisine_words[f], raw=f)
    if len(words) > 1 and words[0] in ("from", "in", "miss", "misses", "missing") and " ".join(words[1:]) in lexicon.ORIGINS and " ".join(words[1:]) not in lx.areas:
        return Unit(f, "cuisine", lexicon.ORIGINS[" ".join(words[1:])], raw=f)
    if words[-1] in DAYNAMES and words[:-1] in ([], ["on"], ["open"], ["open", "on"]):
        return Unit(f, "day", DAYNAMES[words[-1]], raw=f)
    if key is not None:
        return Unit(f, "name", key, raw=f)
    if len(words) > 1 or f not in CHATTER:
        t = lx.term(f)
        # "cheap lunch" is a price and a meal, not a tag of its own.
        if t is not None and not (len(words) > 1 and (all(w in CHATTER for w in words) or words[0] in _PHRASES
                                                                or words[0] in _EDGE and lx.term(" ".join(words[1:])) is not None
                                                                or _two_wishes(words, m))):
            return Unit(f, "text", (t.kind, t.label), raw=f)
    return None


def _lone(w, lx):
    if w in CHATTER:
        return Unit(w, "chatter", raw=w)
    if w.isdigit():
        return Unit("", "word", raw=w)          # a bare number says nothing to a comment
    if w in common_words() or w in spelled_words() or any(ch.isdigit() for ch in w):
        return Unit(w, "word", raw=w)
    if w in lx.known:
        # Somebody tagged a place "carribean" once: known, and still a slip.
        better = lx.speller.fix(w)
        times = 3 if better and skeleton(better) == skeleton(w) else 20
        if better is None or lx.known[better] < times * lx.known[w]:
            return Unit(w, "word", raw=w)
    return Unit(w, "unknown", raw=w)


_ALLERGIC = re.compile(r"\b(?:allerg\w*|celiac|coeliac|gluten|intoleran\w*)\b", re.I)


def _known_well(w, lx):
    return lx.known.get(w, 0) >= 100


def _area_slips(pieces, lx):
    """"los felix": two or three words that are each something, and together an
    area but for one letter. Returns the pieces and what was changed."""
    out, fixed = list(pieces), []
    for i, w in enumerate(out):
        # "grammercy" is a place to the few who spelled it so.
        if len(w) >= 7 and w.isalpha() and w not in lx.areas and not _known_well(w, lx) and lx.people(lx.vocab.names.get(w)) < REAL and w not in common_words() and w not in spelled_words() \
                and w not in lx.m.cuisine_words and lx.term(w) is None:
            near = [a for a in lx.areas if a[0] == w[0] and " " not in a and distance(w, a, 1) == 1 and len(lx.m.areas[lx.areas[a]]) >= REAL]
            if len(near) == 1:
                fixed.append((w, near[0]))
                out[i] = near[0]
    for size in (3, 2):
        for i in range(len(out) - size + 1):
            run = out[i:i + size]
            phrase = " ".join(run)
            if (len(phrase) < 8 or _BREAK & set(run) or all(_known_well(w, lx) for w in run) or lx.area(run) or lx.term(phrase)
                    or lx.vocab.names.get(lx.name_key(phrase))):
                continue
            near = [a for a in lx.areas if a[0] == phrase[0] and a.count(" ") == size - 1 and distance(phrase, a, 1) == 1]
            wrong = [(a, b) for a, b in zip(run, near[0].split()) if a != b] if len(near) == 1 else []
            # "Which places in chicago have lines" names no Chicago Ave.
            if wrong and not any(a in CHATTER for a, _ in wrong):
                fixed += wrong
                out[i:i + size] = near[0].split()
    return out, fixed


def _respell(pieces, units, lx):
    """The pieces with every misspelled word put right, and what was changed.
    Fixed words are read again from the start, because two of them may be one
    phrase ("cappitol hill")."""
    fixed, out = [], list(pieces)
    for u in units:
        if u.kind != "unknown":
            continue
        w = lx.speller.fix(u.raw)
        n = lx.name_speller.fix(u.raw)
        if n and (not w or distance(u.raw, n, 3) < distance(u.raw, w, 3)):
            w = n
        if w and w != u.raw:
            fixed.append((u.raw, w))
            out = [w if p == u.raw else p for p in out]
    return out, fixed


# --- read ---------------------------------------------------------------------

def _is_wish(f, lx):
    """Whether a whole query that is also somebody's name is a wish after
    all: "greek astoria" is a cuisine and an area before it is a place."""
    words = f.split()
    def known(run):
        p = " ".join(run)
        return p in lx.m.cuisine_words or p in lx.areas or p in lx.diets or all(w in CHATTER for w in run)
    if known(words) or f in _PHRASES:
        return True
    return any(known(words[:i]) and known(words[i:]) for i in range(1, len(words)))


# What is said around the name of one place: "is ___ any good". What stands
# in the gap is a name even where it is a word too ("is grill any good").
_FRAMES = [re.compile(p) for p in (
    r"(?:is|was|are|hows|how is|how was) (.+?)(?: (?:really|actually|still))?(?: (?:any good|good|worth it|worth the hype|worth the wait|worth the money|overrated|legit|open|closed))?",
    r"(?:what are your |any )?(?:thoughts|opinions|reviews?|experiences?) (?:on|of|about|for|with) (.+)",
    r"(?:has )?(?:anyone|anybody|any one) (?:been to|tried|eaten at|gone to) (.+?)(?: yet| lately| recently)?",
    r"(?:what is |whats )?(?:what|best thing|best things) (?:to )?(?:order|get|eat) (?:at|from) (.+)",
    r"(.+?) (?:reviews?|menu|opening hours|hours|address|phone number|reservations?|worth it|worth the hype|overrated|any good)",
)]
# An "area" only commenters name is as often one of the city's food halls.
_HALL = frozenset("market marketplace hall building court mall house center greenmarket".split())
REAL = 25                    # TUNE: people for a name that also reads as a wish


def _whole_name(pieces, lx):
    """The place the whole query names, chatter around it aside, or None."""
    words = [p for p in pieces if p not in _BREAK]
    if _praised(words, lx):
        return None
    key = _named(words, lx, 1)
    if key is not None:
        return key
    f = " ".join(words)
    for frame in _FRAMES:
        m = frame.fullmatch(f)
        if m:
            inner = m[1].split()
            key = _named(inner, lx, 10)
            if key is None and len(inner) > 1 and not _is_wish(m[1], lx) and lx.term(m[1]) is None:
                key = _guess_name(inner, lx)
            if key is not None:
                return key
    return _begins(words, lx)


def _named(words, lx, times):
    """The place whose name `words` are, unless they are rather a wish: a dish
    or a tag is one where it is said more than `times` as often as the place."""
    f, key = " ".join(words), _name_at(words, lx, True)
    if key is None:
        return None
    t, n = lx.term(f), lx.people(key)
    # "ramen" and "soup dumplings" are somebody's name too, and never what is meant.
    if t is not None and n * times <= t.n:
        return None
    if _is_wish(f, lx) and n < 150:
        area = lx.areas.get(f)
        hall = area is not None and lx.m.area_label[area] == area and (key in lx.m.official or words[-1] in _HALL)
        # "prince street pizza" and "khmer thai" have a licence; "greek
        # astoria" is what somebody called a place without knowing its name.
        real = area is None and f not in lx.m.cuisine_words and f not in _PHRASES and key in lx.m.official
        if not (hall or real) or n < (15 if real else REAL):
            return None
    return key


def _begins(words, lx):
    """The place whose name begins with the two or more words typed and
    stopped there ("crave fish" for Crave Fish Bar): only where one place is
    far better known than the others that begin so."""
    f = " ".join(words)
    if len(words) < 2 or len(f) < 8 or _is_wish(f, lx) or lx.term(f) is not None or words[-1] in _EDGE:
        return None
    found = sorted(((lx.people(k), k) for s, k in ((s, lx.vocab.names[s]) for s in lx.starts.get(words[0], ())) if s.startswith(f + " ")), reverse=True)
    if not found or found[0][0] < 10:
        return None
    family = lx.family(found[0][1])
    rest = next((n for n, k in found if k not in family), 0)
    return found[0][1] if found[0][0] >= 3 * rest else None


def _double(key, words, lx):
    """The well-known place `key` is a misspelled double of, or None. People
    misspell names in comments too, so "minneta tavern" is a place of its own
    here, with the few people who wrote it so. A place with a licence, or one
    ten people call by that name, is nobody's slip: Maman is not Mama's Too."""
    if lx.people(key) >= 10 or key in lx.m.official:
        return None
    better = _guess_name(words, lx, but=key)
    if better is None or lx.people(better) < 10 * max(1, lx.people(key)):
        return None
    # A slip, and not only a name of nearly the same letters.
    near = lambda w, h: distance(w, h, 1) <= 1 or skeleton(w) == skeleton(h)
    return better if any(all(any(near(w, h) for h in s.split()) for w in words)
                         for w0 in {words[0], lx.name_speller.fix(words[0])} - {None}
                         for s in lx.starts.get(w0, ()) if lx.vocab.names[s] == better) else None


def _guess_name(words, lx, but=None):
    """The place meant by a misspelled or shortened name, or None: the
    best-known one in which every typed word has a word of its own, the same
    or a slip away. The first word leads to the candidates, as it is typed or
    as one of the names' own words."""
    words = [w for w in words if w not in ("the", "and", "restaurant", "nyc")]
    if not words:
        return None
    best = None
    for lead in {words[0], lx.name_speller.fix(words[0])} - {None}:
        for spelling in lx.starts.get(lead, ()):
            have, off = spelling.split(), 0
            if but is not None and (lx.vocab.names[spelling] == but or len(have) != len(words)):
                continue
            for w in words:
                most = 0 if len(w) < 3 else 1 if len(w) < 6 else 2
                d = min(distance(w, h, most) if h != w else 0 for h in have)
                if d > most:
                    break
                off += d
            else:
                key = lx.vocab.names[spelling]
                rank = (off, len(have) != len(words), -lx.people(key))
                if best is None or rank < best[0]:
                    best = (rank, key)
    return best[1] if best else None


def read(query, lx, now=None):
    """What `query` asks of the city `lx` describes. `now` is (weekday, "HH:MM")
    there, for "open now"; without it such a wish stays in the text. Whatever
    somebody types is answered: a text this cannot read is matched as it is."""
    try:
        r = _read(query, lx, now)
    except Exception:
        log.exception("a search could not be read")      # without its words: they are somebody's
        return Reading(text=" ".join(w for w in _lexical(query) if w not in CHATTER))
    if r.place is None:
        _called(query, r, lx)
    else:
        better = _double(r.place, lx.name_key(r.place).split(), lx)
        if better is not None:
            label = lambda k: lx.vocab.labels.get(k, k)
            r.include = [("restaurant", label(k), frozenset([k])) for k in (better, r.place)]
            r.notes.append(f"{label(better)} is shown too, because only {lx.people(r.place)} people wrote “{label(r.place)}”.")
            r.place = None
        elif r.place in lx.m.gone:
            r.notes.append(f"Commenters say {lx.vocab.labels.get(r.place, r.place)} has closed.")
    return r


def _lexical(query):
    from .search import fold
    return fold(query).split()


# How many times more people than its own may use a place's name for something
# else before the name is not taken for it at all. With fewer the place comes
# first in the list of the other meaning.                                 TUNE
USUAL = 60


def _called(query, r, lx):
    """The place of exactly the name typed, where the words were read as a
    wish: "union" is a square and a restaurant, "burger joint" a kind of place
    and one of them. It stands first, before what else the words mean."""
    words = [p for p in _pieces(query) if p not in _BREAK]
    key = _name_at(words, lx, True) if words else None
    n = lx.people(key) if key is not None else 0
    if n < 5 or key in lx.m.gone and n < REAL:
        return
    label = lx.vocab.labels.get(key, key)
    f = " ".join(words)
    if _praised(words, lx):
        r.notes.append(f"There is also a place called {label}.")
        return
    t, area = lx.term(f), lx.areas.get(f)
    other = max(t.n if t is not None else 0, len(lx.m.areas[area]) if area is not None else 0,
                len(lx.m.cuisines[lx.m.cuisine_words[f]]) if f in lx.m.cuisine_words else 0)
    if n * USUAL < other or n < REAL and n * 3 < other:
        if n >= REAL:
            r.notes.append(f"There is also a place called {label}.")
        return
    r.also = key
    r.exclude = [(k, l, keys - {key}) for k, l, keys in r.exclude]
    r.notes.insert(0, f"{label} is a place of that name and comes first. The others are what the words also mean.")


def _read(query, lx, now):
    r, m = Reading(), lx.m
    pieces = _pieces(query)
    if not pieces:
        return r
    key = _whole_name(pieces, lx)
    if key is not None:
        r.place = key
        return r
    if SPANISH & set(pieces):
        pieces = [p for p in pieces if p not in SPANISH_CHATTER]
    pieces, slips = _area_slips(pieces, lx)
    if slips and (key := _whole_name(pieces, lx)) is not None:
        r.place = key
        return r
    r.fixed = slips
    units = _units(pieces, lx)
    if any(u.kind == "unknown" for u in units):
        plain = [w for u in units if u.kind not in ("chatter", "break") for w in u.raw.split()]
        simple = 1 <= len(plain) <= 5 and all(u.kind in ("unknown", "word", "name", "chatter", "break", "text", "cuisine") for u in units)
        again, r.fixed = _respell(pieces, units, lx)
        r.fixed = slips + r.fixed
        better = _units(again, lx) if r.fixed else units
        # Several words that all but spell one name are that name. A single
        # one is, only where it is no nearer to a dish or a cuisine.
        wish = r.fixed and all(u.kind not in ("unknown", "word", "name") for u in better)
        if simple and (len(plain) > 1 or not wish):
            # "peking dcuk" is the dish, whatever house is named for it.
            dish = r.fixed and lx.term(" ".join(p for p in again if p not in _BREAK)) is not None
            key = None if dish else _guess_name(plain, lx)
            if key is not None and lx.people(key) >= 5:
                r.place, r.fixed = key, []
                return r
        if r.fixed:
            # "hewker" is no dish once it is put right, but a place.
            key = _whole_name(again, lx)
            if key is not None:
                r.place, r.fixed = key, []
                return r
        pieces, units = again, better
    elif 2 <= len(pieces) <= 4 and all(u.kind in ("word", "text", "chatter") for u in units) and any(u.kind == "word" for u in units):
        # "taco bother", "hall corner": words, and all but a letter the name of a place.
        key = _guess_name(pieces, lx) if units[0].kind != "chatter" and not any(p in _BREAK for p in pieces) else None
        if key is not None and lx.people(key) >= 10 and len(lx.name_key(key).split()) == len(pieces) and distance(" ".join(pieces), lx.name_key(key), 1) == 1:
            r.place = key
            return r

    for i, u in enumerate(units):
        if u.kind == "amount":
            while i and (units[i - 1].raw in _UNDER or units[i - 1].kind in ("not",) or units[i - 1].raw in ("less than", "no more")):
                i -= 1
                units[i].used = True
    _corrected(units)
    _similar(units, r)
    _exclusions(units, r, lx)
    # "i want thai. wait, we had thai monday": what is ruled out is not asked for.
    for u in units:
        if u.kind == "cuisine" and not u.used and any(k == "cuisine" and l == u.value for k, l, _ in r.exclude):
            u.used = True
    _one_name(units, r, lx)
    if r.place is None:
        _wishes(units, r, lx, now)
    return r


def _corrected(units):
    """"lincoln park, sorry i meant lincoln square": what is named again after
    it takes the place of what was."""
    for i, u in enumerate(units):
        if u.kind == "correct":
            u.used = True
            for kind in ("area", "cuisine", "name"):
                if any(v.kind == kind for v in units[i + 1:]):
                    for v in units[:i]:
                        v.used = v.used or v.kind == kind


# Said of a place by somebody who wants another like it, before or after its
# name: "hop alley is my personality. what else", "alo is booked, next best thing".
_ANOTHER = re.compile(
    r"\b(?:(?:what|who|where|anything|anywhere) else|other (?:places|spots|restaurants|options)|next best|more (?:like (?:it|that)|of (?:it|that))"
    r"|same (?:sort|kind|idea|thing|type|deal)|(?:that|this) (?:sort|kind) of|in that (?:family|lane|vein)|or (?:something )?similar|whe?re? next|whats next|where (?:do|should) (?:we|i) go (?:after|next)"
    r"|cousin|sibling|on par|on the level of|level|closest to|close to it|my (?:fave?|favou?rite|personality|benchmark|go to)|gang|ish|beats?|better than"
    r"|(?:packed|booked|full|sold out|impossible to get|too far|is far)|minus the|for less|for people who|10 10)\b")
# Asked about a place and no wish of its own.
_ABOUT = frozenset("reservation reservations resy booking menu price prices hours dress code review reviews wait worth hype address phone fall falling off still now vs versus one".split())


def _one_name(units, r, lx):
    """What a name among other words is there for: the place itself, others
    like it, or several places to choose between."""
    names = [u for u in units if u.kind == "name" and not u.used]
    keys = list(dict.fromkeys(u.value for u in names))
    if not keys or r.similar is not None:
        return
    said = " ".join(u.raw for u in units if u.kind != "break")
    rest = [u for u in units if not u.used and u.kind not in ("name", "chatter", "break", "skip", "near", "notreally") and u.raw not in _ABOUT]
    areas = [u for u in rest if u.kind == "area"]
    near = any(u.kind == "near" and units[i + 1:i + 2] and units[i + 1].kind == "name" for i, u in enumerate(units))
    if near:
        return
    # "does pasadena have a langers", of a place that is not there: one like it.
    there = frozenset().union(*(lx.m.areas[u.value] for u in areas))
    asks = re.search(r"\b(?:have|has|find|got|there|need|want) (?:an?|another)\b", said)
    elsewhere = (areas and asks and len(names[0].raw) >= 6 and not any(u.kind == "cuisine" for u in rest)
                 and lx.people(keys[0]) >= REAL and not (lx.family(keys[0]) & there))
    if _ANOTHER.search(said) or len(keys) == 1 and elsewhere:
        r.similar = keys[0]
        for u in units:
            u.used = u.used or u.kind in ("name", "like", "liked")
    elif len(keys) == 1 and all(u.kind in ("area", "diet") for u in rest):
        r.place = keys[0]
    elif len(keys) > 1 and not rest:
        r.include += [("restaurant", lx.vocab.labels.get(k, k), frozenset([k])) for k in keys]
        for u in names:
            u.used = True


def _similar(units, r):
    """"like X", "X vibes", "if i love X": the name is what to resemble."""
    for i, u in enumerate(units):
        if u.kind != "name" or u.used:
            continue
        before = [v for v in units[max(0, i - 3):i] if v.kind not in ("chatter", "text", "word", "wish")]
        after = units[i + 1] if i + 1 < len(units) else None
        ruled_out = any(v.kind == "not" for v in units[max(0, i - 3):i])
        if ruled_out:
            continue
        # "tavernetta but not as fancy"; what it should not be is read after this.
        less = after is not None and after.raw == "but not" and units[i + 2:i + 3] and units[i + 2].raw in ("as", "so", "too", "that", "quite")
        if (before and before[-1].kind == "like") or (after is not None and after.kind == "liked") or less:
            r.similar, u.used = u.value, True
            for v in units[max(0, i - 3):i + 2]:
                if v.kind in ("like", "liked"):
                    v.used = True
            return


# Joins two things that are ruled out together.
_JOIN = frozenset(("or", "and", "nor", ",", "/", "&"))
_PASS = frozenset("all way out being a an the any another more too so super very really that in at on near from around crazy overly just like of to be been is it huge big giant massive insane ridiculous terrible endless horrible".split())


# What rules out the thing said before it: "uchi is out", "casa bonita aside",
# "rino is too expensive, where instead", "we did alinea and it wasnt for us".
_DISMISSED = re.compile(r"^(?:is out|are out|aside|excluded|(?:doesnt|dont) count|(?:is|are) an? (?:hard |big )?no|is (?:kind of |kinda |such )?a trek|(?:and |but )?(?:honestly )?(?:it )?(?:wasnt|isnt|was not|is not) (?:really )?(?:for|my|our)"
                        r"|(?:is|are|was|were|seems?|feels?) (?:way |just )?too .*\binstead)\b")


def _dismissed(units, i):
    if units[i + 1:i + 2] and units[i + 1].kind == "break":
        return False
    if _DISMISSED.match(" ".join(v.raw for v in units[i + 1:] if v.kind != "break")):
        for v in units[i + 1:i + 10]:
            if v.kind == "break" or v.raw == "instead":
                break
            if v.kind in ("cuisine", "area", "name"):
                break
            v.used = True
        return True
    return False


def _exclusions(units, r, lx):
    from .meaning import fold
    m = lx.m
    i = 0
    while i < len(units):
        cue = units[i]
        if cue.kind in ("cuisine", "area", "name") and not cue.used and _dismissed(units, i):
            _rule_out(units, i, Unit("", "not"), r, lx)
            # "oscars and rubios excluded"
            j = i - 1
            while j > 0 and units[j].raw in _JOIN and units[j - 1].kind == cue.kind and not units[j - 1].used:
                _rule_out(units, j - 1, Unit("", "not"), r, lx)
                j -= 2
            i += 1
            continue
        if cue.kind not in ("not", "not_area") or cue.used:
            i += 1
            continue
        j = i + 1
        while j < len(units) and (units[j].raw in _PASS or units[j].kind == "near"):
            j += 1
        if j >= len(units) or units[j].kind == "break":
            i += 1
            continue
        took = _rule_out(units, j, cue, r, lx)
        if not took:
            i += 1
            continue
        cue.used = True
        for v in units[i + 1:j]:
            v.used = True
        kind = units[j].kind
        # "ippudo and ichiran", "brooklyn or queens": what is joined to it and is the same kind of thing.
        while True:
            k = j + 1
            while k < len(units) and units[k].raw in _JOIN:
                k += 1
            while k < len(units) and k > j + 1 and (units[k].raw in _PASS or units[k].kind == "not"):
                k += 1
            if k == j + 1 or k >= len(units) or units[k].used:
                break
            # A comma alone starts a new wish: "not italian, sushi" wants sushi.
            joined = {v.raw for v in units[j + 1:k]}
            # "pizza or hot dogs" are of one kind to whoever says it.
            if units[k].kind != kind and not (joined & {"or", "nor"} and {kind, units[k].kind} <= {"cuisine", "text", "word"}):
                break
            later = any(v.raw in ("or", "nor", "and") for v in units[k + 1:k + 3])
            if not (joined & {"or", "nor", "and", "/"} or later):
                break
            if not _rule_out(units, k, cue, r, lx):
                break
            for v in units[j + 1:k]:
                v.used = True
            j = k
        i = j + 1


_GOES_WITHOUT = {"gluten": "gluten free", "dairy": "dairy free", "lactose": "dairy free", "nuts": "nut allergy", "peanuts": "nut allergy",
                 "meat": "vegetarian", "animal products": "vegan"}


def _rule_out(units, j, cue, r, lx):
    """Takes unit `j` as ruled out. False where the cue does not reach it."""
    m, u = lx.m, units[j]
    if cue.kind == "not_area" and u.kind != "area":
        return False
    if cue.raw == "less" and u.raw not in lexicon.INSTEAD:
        return False
    # The longest of the next words that has an opposite: "long wait", "tourist traps".
    for n in (3, 2, 1):
        run = units[j:j + n]
        phrase = " ".join(v.raw for v in run)
        if len(run) == n and phrase in lexicon.INSTEAD:
            u.text, u.used = lexicon.INSTEAD[phrase], False
            u.kind, u.value = ("wish", u.text) if u.text in lexicon.WISHES else ("text", None)
            if phrase in lexicon.SHUNNED:
                r.against.append(lexicon.SHUNNED[phrase])
            for v in run[1:]:
                v.used = True
            if j + n < len(units) and units[j + n].raw in ("needed", "required", "necessary"):
                units[j + n].used = True
            return True
        if len(run) == n and phrase in lexicon.SAME_KIND:
            keys, name = m.described(phrase).union(*(m.described(w) for w in lexicon.SAME_KIND[phrase])), m.cuisine_words.get(phrase)
            # A bakery is one by its licence too, where nobody calls it that.
            r.exclude.append(("cuisine", name, keys | m.cuisines[name]) if name else ("tag", phrase, keys))
            for v in run:
                v.used = True
            return True
    if u.raw in _GOES_WITHOUT:
        # Who cannot do gluten asks for a gluten free place.
        u.kind, u.value = "diet", _GOES_WITHOUT[u.raw]
        return True
    if u.kind == "cuisine" and "slice" in u.raw:
        # "pizza, but not a slice joint" is still after pizza.
        r.exclude.append(("tag", u.raw, m._tagged(lexicon.WISHES["pizza by the slice"][1])))
    elif u.kind == "cuisine":
        r.exclude.append(("cuisine", u.value, m.cuisines[u.value]))
    elif u.kind == "area" and u.raw != "msg":
        r.exclude.append(("area", m.area_label[u.value], m.areas[u.value]))
    elif u.kind == "name":
        r.exclude.append(("restaurant", lx.vocab.labels.get(u.value, u.value), lx.family(u.value)))
    elif u.kind in ("dear",):
        u.kind, u.used = "cheap", False
        return True
    elif u.kind == "cheap":
        u.kind, u.used = "dear", False
        return True
    elif u.kind in ("late", "clock") or u.kind == "wish" and u.value in ("late night", "open 24 hours"):
        # "bars not open late": the places that are, left out.
        late = m.said_late | frozenset(k for k in m.hours if sum(k in m.open_at(d, "23:15") for d in range(7)) >= 2) if u.kind != "clock" else m.said_all_night
        r.exclude.append(("hours", "open late" if u.kind != "clock" else "open 24 hours", late))
    elif u.kind in ("now", "at", "day"):
        # "not open now", "not sunday": nobody means the places that are shut
        # then, and which they do mean the words do not say.
        r.ignored.append(u.raw)
    elif u.kind == "area" and u.raw == "msg":
        r.ignored.append(u.raw)                 # what is in the food, not the arena
    elif u.kind == "wish":
        r.exclude.append(("tag", u.raw, m._tagged(lexicon.WISHES[u.value][1][:3], .2)))
    elif u.kind == "diet":
        r.exclude.append(("tag", u.raw, m.described(u.raw)))
    elif u.raw in ("chain", "chains", "franchise", "franchises"):
        r.exclude.append(("chain", "chains", m.chains | m.described("chain")))
    elif u.kind == "text":
        r.exclude.append(("tag", u.raw, m.described(u.raw)))
    elif u.kind in ("word", "unknown") and len(u.raw) > 2 and (key := lx.loose_name(u.raw)) is not None:
        r.exclude.append(("restaurant", lx.vocab.labels.get(key, key), lx.family(key)))
    elif u.kind in ("word", "unknown"):
        keys = m.described(u.raw)
        if keys or any(t.startswith(u.raw + " ") for t in lx.vocab.terms["dish"]):      # see _not_that_kind
            r.exclude.append(("tag", u.raw, keys))
        else:
            r.ignored.append(u.raw)
    else:
        return False
    u.used = True
    return True


# Cuisines whose word is also just an adjective, or a kind of room.
LOOSE = frozenset(("Southern", "American", "New American", "Bar"))


# Says the same as "not a chain".
_INDEPENDENT = frozenset(("independent", "independently owned", "locally owned"))


def _wishes(units, r, lx, now):
    """What is left: filters, prices, hours, and the text."""
    m = lx.m
    areas, cuisines, exact = [], [], []
    late = at = day = part = None
    out = []                                  # the units whose words go to the comments
    names = [u for u in units if u.kind == "name" and not u.used]
    described = any(u.kind in ("cuisine", "area", "diet") and not u.used for u in units)
    for i, u in enumerate(units):
        if u.used or u.kind in ("break", "skip", "notreally"):
            continue
        after = next((v for v in units[i + 1:] if not v.used), None)
        if u.kind == "area":
            areas.append(u)
        elif u.kind == "cuisine":
            cuisines.append(u)
            out.append(u)
            if u.value == "Pizza" and re.search(r"\bslices?\b", u.raw):
                out.append(Unit("pizza by the slice", "wish", "pizza by the slice", raw=u.raw))
        elif u.kind == "diet":
            r.maybe.append(("diet", u.value, m.diets[u.value]))
            out.append(Unit(u.value, "text", ("diet", u.value), raw=u.raw))
        elif u.raw in _INDEPENDENT:
            r.exclude.append(("chain", "chains", m.chains | m.described("chain")))
        elif u.kind == "wish" or u.raw == "outside":
            out.append(Unit(u.raw, "wish", u.value or "outdoor seating", raw=u.raw))
        elif u.kind in ("cheap", "mid", "dear", "amount"):
            _price(u, r, m, out)
        elif u.kind == "now":
            # "still open at 2am" is about two in the morning.
            at = at or (None if any(v.kind == "at" for v in units) else ("now",))
        elif u.kind == "clock":
            exact.append("04:00")
            out.append(Unit(u.raw, "wish", "open 24 hours", raw=u.raw))
        elif u.kind == "at":
            exact.append(u.value)
            if not "05:00" <= u.value < "22:00":
                out.append(Unit(u.raw, "wish", "late night", raw=u.raw))
        elif u.kind == "late":
            late = True
            out.append(Unit(u.raw, "wish", "late night", raw=u.raw))
        elif u.kind == "day":
            day = u.value
        elif u.kind == "name":
            if len({v.value for v in names}) == 1 and not described:
                r.place = u.value
            else:
                out.append(u)
        elif u.kind in ("not", "not_area", "like", "liked", "near"):
            if u.kind == "liked" and u.raw != "but" and out:
                out.append(Unit(u.raw, "word", raw=u.raw))
        else:
            out.append(u)
            if u.raw in PARTS:
                part = PARTS[u.raw]
    if cuisines:
        # "thai that does spicy southern food" is not after the American South.
        narrow = [u for u in cuisines if u.value not in LOOSE]
        for u in cuisines:
            if narrow and u.value in LOOSE:
                u.kind = "word"
        names_ = list(dict.fromkeys(u.value for u in narrow or cuisines))
        for n in names_:
            r.include.append(("cuisine", n, m.cuisines[n]))
    if not areas:
        for u in units:
            for word, area in lexicon.WISH_AREAS.get(m.sub, {}).items():
                if u.kind == "wish" and word in u.raw.split() and area in m.areas:
                    areas = [Unit(area, "area", area, raw=area)]
    if areas:
        r.include += _areas_of(areas, units, m)
    _hours(r, m, now if at else None, exact, day, late, part)
    _settle(r, m, out)
    _spoil(r, m, out)
    r.text, r.terms = _text(out, units, lx)
    _not_that_kind(r, m)
    known = [m._tagged(t) for t in r.terms if t[0] in lexicon.CAFE_TERMS]
    if known:
        # A tea house known for its matcha, and a bakery with tables for its pastries.
        r.include = [(k, name, keys.union(*known)) if (k, name) == ("cuisine", "Coffee") else (k, name, keys) for k, name, keys in r.include]
    # Somebody at the table eats meat, so a kitchen without any is no answer.
    if any(k[1] in ("vegetarian", "vegan") for u in out if u.kind == "text" and (k := u.value)) and _MEAT_TOO.search(" ".join(u.raw for u in units)):
        r.exclude.append(("tag", "no meat", m.meatless()))
        r.maybe = [f for f in r.maybe if f[0] != "diet"]        # those known for it are the meatless ones
    _tell(r, m, out)
    _akin(r, m, any(u.kind in ("cheap", "mid") and not u.used for u in units))
    _thin(r, lx)
    _say(r, m)
    r.unknown = [u.raw for u in units if u.kind == "unknown" and not u.used]


_MEAT_TOO = re.compile(r"\b(?:(?:eats?|loves?|wants?|likes?|needs?) (?:only |mostly |basically |his |her |their )*meat|meat (?:eaters?|lovers?)|carnivores?|omnivores?|mixed (?:group|party|table|crowd))\b")


THAT_KIND = 0.3              # TUNE: of those who name the food at a place, how many name that kind of it


def _not_that_kind(r, m):
    """"Burgers but not smash" means the places whose burger is a smash burger.
    Hardly anybody calls a place just "smash", so the word is looked for
    together with the food it was said of."""
    foods = {t[0].split()[-1] for t in r.terms if len(t) == 1 or t[0] in m.cuisine_words} | {w for k, n, _ in r.include if k == "cuisine" for w in lexicon.CUISINES[n][1]}
    for i, (kind, word, keys) in enumerate(r.exclude):
        if kind != "tag":
            continue
        for food in foods - {word}:
            of = m.counted((food, food + "s", food.removesuffix("s")))
            named = m.counted(tuple(f"{word}{gap}{f}" for f in (food, food + "s", food.removesuffix("s")) for gap in (" ", "")))
            if named:
                alone = m.counted((word,))
                keys = keys | {k for k, n in of.items() if max(named.get(k, 0), alone.get(k, 0)) >= max(3, THAT_KIND * n)}
        r.exclude[i] = (kind, word, keys)
    r.ignored += [word for kind, word, keys in r.exclude if kind == "tag" and not keys]
    r.exclude = [f for f in r.exclude if f[0] != "tag" or f[2]]


def _tell(r, m, out):
    """The places where somebody says of each thing that they have it. One
    person is enough: nine in ten places that nobody says it of do not have
    it, however near their comments come to the words."""
    wishes = {tuple(lexicon.WISHES[u.value][1]) for u in out if u.kind == "wish"}
    if any(u.kind == "wish" and u.value == "pizza by the slice" for u in out):
        r.unlike |= m.lacking("slice")
    for t in r.terms:
        if len(t) == 1 and tuple(t) not in wishes and t[0] not in lexicon.PLAIN_TERMS and t[0] not in NO_TERMS:
            lack = m.lacking(t[0])
            r.unlike |= lack
            has = frozenset(m.counted(t)) - lack
            r.tell.append(has)
            # Short of a "gluten free pizza" somebody at least has to say pizza.
            whole = t[0].split()[-1]
            if whole != t[0] and whole not in lexicon.PLAIN_TERMS and (some := m.counted((whole,))):
                r.tell.append(has.union(some) - lack)
    r.tell += [frozenset(m.counted(lexicon.DIETS[u.value[1]][1])) | m.diets[u.value[1]] for u in out if u.kind == "text" and u.value and u.value[0] == "diet"]
    # A cuisine that nobody there has was made into words (_settle).
    r.tell += [frozenset(m.counted(lexicon.CUISINES[u.value[1]][1] + lexicon.CUISINES[u.value[1]][2])) | m.cuisines[u.value[1]]
               for u in out if u.kind == "text" and u.value and u.value[0] == "cuisine"]
    r.tell += [frozenset(m.counted(lexicon.WISHES[u.value][1])) for u in out if u.kind == "wish" and u.value in lexicon.TOLD_WISHES]
    r.tell = [has for has in r.tell if has]
    if not r.tell or not any(k == "area" for k, _, _ in r.include):
        return
    # Where hardly anybody there has it, those a little further who do.
    has = frozenset.intersection(*r.tell)
    there = _left(r)
    if len(there & has) >= FEW:
        return
    i, (_, label, keys) = next((i, f) for i, f in enumerate(r.include) if f[0] == "area")
    name = next((n for n, said in m.areas.items() if said is keys and m.area_label[n] == label), None)
    more = (m.around(name) & has) - keys if name else frozenset()
    r.include[i] = ("area", label, keys | more)
    if _left(r) != there:
        r.notes.append(f"Hardly anybody names that in {label if label[0].isupper() else label.title()}, so places a little further away that have it are listed too.")
    else:
        r.include[i] = ("area", label, keys)


def _akin(r, m, cheap):
    """What is like another place is of its kind and about its price, before
    any comments are compared: by those alone Raoul's, known for a burger, is
    like the burger places."""
    if r.similar is None:
        return
    gone, kind = set(), m.akin(r.similar)
    if kind is not None:
        left = _left(r)
        if len(kind[1] if left is None else kind[1] & left) >= KIND:
            gone |= m.people.keys() - kind[1]
            r.notes.append(f"Only {kind[0]} places are compared with it.")
    dressed = m.counted(lexicon.DRESSED)
    if dressed.get(r.similar, 0) >= max(3, .02 * m.people[r.similar]):
        left = _left(r)
        some = frozenset(dressed) - gone if left is None else left & dressed.keys() - gone
        if len(some) >= KIND:
            gone |= m.people.keys() - dressed.keys()
    tier = m.price.get(r.similar) or (3 if r.similar in m.seems_dear else 1 if r.similar in m.seems_cheap else None)
    if tier is not None:
        if cheap:
            gone |= m.dearer(max(1, min(2, tier - 1)))
        elif tier >= 3:
            gone |= m.below(tier - 1)
        else:
            gone |= m.dearer(tier + 1)
    if r.similar not in m.spoiled("counter"):
        gone |= m.spoiled("counter")
    r.unlike |= gone


def _spoil(r, m, out):
    """Leaves out the places more people say the opposite of. What stands for
    a wish finds a place, and nine who call it loud have to count too."""
    names = [k for k, _, _ in r.exclude]
    table = not any(lexicon.OVER_THE_COUNTER & set(u.raw.split()) for u in out) and not any(k == "cuisine" and l in ("Coffee", "Bakery") for k, l, _ in r.include)
    for what in dict.fromkeys(r.against + [w for u in out if u.kind == "wish" for w in lexicon.SPOILS.get(u.value, ())]):
        if what == "counter" and not table:
            continue
        keys = m.spoiled(what)
        if keys:
            label = what.removeprefix("very ") if what != "counter" else "counter service"
            r.exclude = [f for f in r.exclude if f[:2] != ("tag", label) or not f[2] <= keys]       # "loud" says all that "very loud" does
            if not any(f[:2] == ("tag", label) for f in r.exclude):
                r.exclude.append(("tag", label, keys))


def _areas_of(areas, units, m):
    """The areas as filters: alternatives, unless one lies inside another.
    "williamsburg brooklyn" is Williamsburg, and "little italy college st" the
    part both hold."""
    names = list(dict.fromkeys(u.value for u in areas))
    if len(names) > 1:
        joined = any(u.raw in ("or", "and", "/", ",") for u in units[units.index(areas[0]):units.index(areas[-1])])
        kept = [n for n in names if not any(o != n and len(m.areas[o] & m.areas[n]) >= 0.7 * len(m.areas[o]) and len(m.areas[o]) < len(m.areas[n])
                                            for o in names)] or names
        if not joined and len(kept) > 1:
            both = frozenset.intersection(*(m.areas[n] for n in kept))
            if len(both) >= 5:
                return [("area", m.area_label[kept[0]], both)]
        names = kept
    return [("area", m.area_label[n], m.areas[n]) for n in names]


def _price(u, r, m, out):
    if u.kind == "amount":
        tier = tier_for(u.value)
        r.exclude.append(("price", f"over ${u.value:.2f}".replace(".00", ""), m.dearer(tier)))
        if tier <= 2:
            out.append(Unit("cheap" if tier == 1 else "reasonably priced", "wish", "cheap" if tier == 1 else "reasonably priced", raw=u.raw))
    elif u.kind == "cheap":
        r.exclude.append(("price", "expensive", m.dearer(2)))
        out.append(Unit("cheap", "wish", "cheap", raw=u.raw))
    elif u.kind == "mid":
        r.exclude.append(("price", "very expensive", m.dearer(3) | m.seems_dear))
        out.append(Unit("reasonably priced", "wish", "reasonably priced", raw=u.raw))
    else:
        r.exclude.append(("price", "cheap", m.below(3)))
        out.append(Unit("splurge", "wish", "splurge", raw=u.raw))


def _hours(r, m, now, exact, day, late, part):
    """Hours as filters. One place in five has known hours, so a moment keeps
    to the places known to be open then or, for the night, spoken of as open
    late (r.maybe: only where that leaves enough), and always leaves out the
    ones known to be shut. A meal only does the latter."""
    if now:
        r.include.append(("hours", "open now", m.open_at(*now)))
    if exact:
        # Any two nights of the week will do for "at 2am" when no day is named.
        days = [day] if day is not None else range(7)
        keys = collections.Counter(k for d in days for at in exact for k in m.open_at(d, at))
        need = len(exact) if day is not None else 2 * len(exact)
        known = frozenset(k for k, n in keys.items() if n >= need)
        shut = frozenset(m.hours) - known
        said = m.said_all_night if "04:00" in exact else m.said_late | m.until(max(exact)) if any(not "05:00" <= at < "22:00" for at in exact) else frozenset()
        r.exclude.append(("hours", "closed at " + ", ".join(exact), shut))
        r.maybe.append(("hours", "open " + ", ".join(exact), known | said - shut))
    elif day is not None:
        r.exclude.append(("hours", "closed " + ("mon tues wednes thurs fri satur sun".split()[day] + "day"),
                          m.shut_on(day) if not part else m.shut_at(day, part)))
    if late:
        nights = collections.Counter(k for d in range(7) for k in m.open_at(d, "23:15"))
        shut = frozenset(k for k in m.hours if nights[k] < 2)
        r.exclude.append(("hours", "closed late", shut))
        r.maybe.append(("hours", "open late", (frozenset(m.hours) | m.said_late) - shut))
    elif part and day is None and not exact and part in ("09:00", "19:00"):
        ever = collections.Counter(k for d in range(7) for k in m.open_at(d, part))
        r.exclude.append(("hours", "closed at " + ("breakfast" if part == "09:00" else "dinner"),
                          frozenset(k for k in m.hours if ever[k] < 2)))


# Said with a wish and no wish of its own: nobody tags a place "dinner", so
# as a term it would only speak for the few places somebody did.
NO_TERMS = frozenset(("dinner", "lunch", "food", "meal", "night", "weeknight", "weekend", "bowl", "dishes", "dish", "menu", "restaurant", "lunch spot", "work"))
ENOUGH = 8                   # TUNE: places a filter on a thin fact has to leave
KIND = 30                    # TUNE: places of one kind to choose the fifteen most alike from
FEW = 3                      # TUNE: places a cuisine has to have inside the other filters


def _left(r):
    """The places the filters leave, or None where there are none to keep to."""
    groups = {}
    for k, _, keys in r.include:
        groups[k] = groups.get(k, frozenset()) | keys
    if not groups:
        return None
    return frozenset.intersection(*sorted(groups.values(), key=len)).difference(*(keys for _, _, keys in r.exclude))


def _settle(r, m, out):
    """A cuisine that all but nobody has within the area becomes words to
    match, so that "peruvian in boulder" answers with the nearest thing in
    Boulder instead of nothing."""
    if any(k == "cuisine" for k, _, _ in r.include):
        if len(_left(r)) < FEW:
            lost = [f[1] for f in r.include if f[0] == "cuisine"]
            where = [f[1] for f in r.include if f[0] == "area"]
            places = f"{' or '.join(lost)} places are known here" + (f" in {' or '.join(w if w[0].isupper() else w.title() for w in where)}" if where else "")
            r.notes.append(("Hardly any " if _left(r) else "No ") + places + ", so these are the places whose comments come nearest to it.")
            for k, name, _ in [f for f in r.include if f[0] == "cuisine"]:
                out.insert(0, Unit(name + " food", "text", ("cuisine", name), raw=name))
            r.include = [f for f in r.include if f[0] != "cuisine"]


def _thin(r, lx):
    """A filter on a thin fact comes in only where enough places are known to
    pass it, and where they have the dish that was asked for: eight places
    open late are no help to somebody after tacos when none has any. A diet is
    kept to all the same: whoever is vegan cannot take the brunch without."""
    if not r.maybe:
        return
    have = [lx.m.counted(t).keys() for t in r.terms if len(t) == 1]      # a wish with one name is a dish, or as plain as one
    for f in r.maybe:
        now = _left(r)
        keys = f[2].difference(*(gone for _, _, gone in r.exclude)) if now is None else now & f[2]
        for h in have if f[0] == "hours" else ():
            keys = keys & h
        if len(keys) >= ENOUGH:
            r.include.append(f)
            if f[0] == "hours":     # none of these is known to be shut: once is enough to say it
                r.exclude = [x for x in r.exclude if x[0] != "hours" or not x[1].startswith("closed " + f[1].removeprefix("open ")) and x[1] != "closed at " + f[1].removeprefix("open ")]
        elif f[0] == "diet":
            r.notes.append(f"Hardly anybody says of a place here that fits that it is {f[1]}, so ask before you go.")


def _say(r, m):
    """A sentence for each fact the site has for only some places, so that a
    list kept by one does not pass for all there is."""
    def share(known):
        n = sum(1 for k in known if k in m.people and m.people[k] >= 5)
        of = max(1, sum(1 for v in m.people.values() if v >= 5))
        return f"known for {max(1, round(100 * n / of))}% of places here" if n else ""
    kinds = {k for k, _, _ in r.include}
    asked = kinds | {k for k, _, _ in r.exclude}        # counted only where it is said: it goes over every place
    hours, price = (share(known) if kind in asked else "" for kind, known in (("hours", m.hours), ("price", m.price)))
    if _ALLERGIC.search(r.text) or any(_ALLERGIC.search(l) for k, l, _ in r.include if k == "diet"):
        r.notes.append("What is safe with an allergy is known here only from what commenters say, so ask the restaurant.")
    if "hours" in kinds:
        r.notes.append(f"Opening hours are {hours or 'not known here'}, and only places known or said to be open then are listed.")
    elif any(k == "hours" and l.startswith("open") for k, l, _ in r.exclude):
        r.notes.append(f"Opening hours are {hours or 'not known here'}. Those known or said to be open then are left out, others may be too.")
    elif any(k == "hours" for k, _, _ in r.exclude):
        r.notes.append(f"Opening hours are {hours}. Those known to be closed then are left out, the rest may be." if hours
                       else "Opening hours are not known here, so any of these may be closed then.")
    if any(k == "price" for k, _, _ in r.exclude):
        r.notes.append(f"Prices are {price}. For the rest this goes by what commenters say." if price
                       else "Prices are not known here, so this goes by what commenters say.")


def _text(out, units, lx):
    """The words left for the comments, and the tags and dishes among them.
    What a filter says is not said again: with nothing else left the text is
    empty and the filtered board answers. A small word stays only between two
    words it joined as typed ("chicken and waffles")."""
    places = {id(u): i for i, u in enumerate(units)}
    words, terms, joins, last = [], [], [], None
    for u in out:
        i = places.get(id(u))
        if u.kind == "chatter":
            joins.append((i, u.raw))
            continue
        if u.kind == "cuisine" or not u.text:
            joins, last = [], None
            continue
        if u.kind == "wish":
            terms.append(lexicon.WISHES[u.value][1])
        elif u.kind == "text" and u.value:
            kind, name = u.value
            if u.raw not in NO_TERMS:
                terms.append(lexicon.DIETS[name][1] if kind == "diet" else lexicon.CUISINES[name][1] + tuple(lexicon.CUISINES[name][2]) if kind == "cuisine" else (name,))
        if u.text in words:
            continue
        if last is not None and i is not None and [j for j, _ in joins] == list(range(last + 1, i)):
            words += [w for _, w in joins if w in _KEEP_INSIDE]
        words.append(u.text)
        joins, last = [], i
    return " ".join(words), list(dict.fromkeys(tuple(t) for t in terms))


# Hours behind UTC in winter. All seven cities change their clocks on the
# American dates, and the machine the site runs on has no time zones of its
# own to ask (narrow.ZONES asks the database, which a reading does not).
BEHIND = {"America/New_York": 5, "America/Toronto": 5, "America/Chicago": 6, "America/Denver": 7, "America/Los_Angeles": 8}


def local(zone, utc=None):
    """The date and time in one of the cities, or None for another zone."""
    if zone not in BEHIND:
        return None
    utc = utc or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    local = utc - datetime.timedelta(hours=BEHIND[zone])
    # Summer time: from 2:00 on March's second Sunday to 1:00 (winter's
    # count) on November's first.
    march, november = datetime.datetime(local.year, 3, 8, 2), datetime.datetime(local.year, 11, 1, 1)
    start = march + datetime.timedelta(days=(6 - march.weekday()) % 7)
    end = november + datetime.timedelta(days=(6 - november.weekday()) % 7)
    if start <= local < end:
        local += datetime.timedelta(hours=1)
    return local


def clock(zone, utc=None):
    """(weekday, "HH:MM") now in one of the cities, or None for another zone.
    SEARCH_NOW ("4,20:00") fixes it, for scoring against judged answers."""
    fixed = os.environ.get("SEARCH_NOW")
    if fixed:
        day, at = fixed.split(",")
        return int(day), at
    now = local(zone, utc)
    return None if now is None else (now.weekday(), now.strftime("%H:%M"))
