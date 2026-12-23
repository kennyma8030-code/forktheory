"""One spelling for one term, and the shorter terms a longer one contains.

People write "banh mi", "bahn mi" and "banh mis", and the extraction copies
them, so two places praised for one dish can share no term at all. And "detroit
style pizza" says pizza too, which an exact match on whole terms never sees.
"""

import re
import unicodedata

from names import shorter

SMALL = set("a an the and n y e of with w in on at de la el los las al con style styled type inspired".split())
# Words that add nothing when the term says something else: "taco spot", "thai food".
FILLER = set("spot place joint restaurant food cuisine option item dish menu shop good great best really".split())
# Unless the two words name one thing: a food hall is not a hall, and "fast"
# would make fast food of every fast casual place.
WHOLE = re.compile(r"\b(fast|comfort|soul|street|bar|pub) food\b|\bfood (truck|hall|court|cart|trailer|market|festival|event|challenge)\b"
                   r"|\b(tasting|set) menu\b|\b(deep|side) dish\b|\bbottle shop\b")
SAME = {
    "bahn mi": "banh mi", "banh mis": "banh mi", "barbecue": "bbq", "barbeque": "bbq", "bar b q": "bbq", "bar b que": "bbq",
    "kbbq": "korean bbq", "k bbq": "korean bbq", "ayce": "all you can eat", "hotpot": "hot pot", "szechuan": "sichuan",
    "szechwan": "sichuan", "doughnut": "donut", "xlb": "soup dumpling", "xiaolongbao": "soup dumpling", "xiao long bao": "soup dumpling",
    "bubble tea": "boba", "milk tea": "boba", "boba tea": "boba", "kabob": "kebab", "kebob": "kebab", "kabab": "kebab", "texmex": "tex mex",
    "smashburger": "smash burger", "smashed burger": "smash burger", "cheeseburger": "burger", "hamburger": "burger", "cheese steak": "cheesesteak",
    "hotdog": "hot dog", "new york city": "ny", "new york": "ny", "nyc": "ny", "gf": "gluten free", "froyo": "frozen yogurt",
    "sando": "sandwich", "sammie": "sandwich", "sammy": "sandwich", "kfc": "korean fried chicken", "cafeteria": "cafeteria",
    "roti": "roti", "philly cheesesteak": "cheesesteak", "philly cheese steak": "cheesesteak", "veggie": "vegetarian", "chai": "chai",
    "cappuccino": "coffee", "latte": "coffee", "cortado": "coffee", "americano": "coffee", "cold brew": "coffee", "drip coffee": "coffee",
    "pour over": "coffee", "old fashion": "old school", "oldschool": "old school", "fancy": "upscale", "high end": "upscale", "bougie": "upscale",
    "special occasion": "special occasion", "anniversary": "special occasion", "celebration": "special occasion", "birthday dinner": "special occasion",
    "date spot": "date night", "date": "date night", "romantic": "date night", "cheap eat": "cheap", "budget": "cheap", "affordable": "cheap",
    "inexpensive": "cheap", "family friendly": "kid friendly", "patisserie": "pastry", "hand pulled noodle": "hand pulled noodle",
    "gyoza": "dumpling", "cocktail bar": "cocktail bar", "pint": "beer", "brew pub": "brewpub", "detroit": "detroit", "coffeeshop": "coffee",
}
_BY_LEN = sorted(SAME, key=lambda t: -len(t.split()))
_SAME = re.compile(r"\b(" + "|".join(map(re.escape, _BY_LEN)) + r")\b")


def _one(w):
    if len(w) <= 3 or w.endswith(("ss", "us", "is")):
        return w
    if w.endswith("ies") and len(w) > 5 and w[:-1] not in ("cookie", "smoothie", "brownie", "veggie", "foodie", "pierogie", "zombie"):
        return w[:-3] + "y"
    if w.endswith("oes"):
        return w[:-2]
    if w.endswith(("ches", "shes", "xes", "sses")):
        return w[:-2]
    return w[:-1] if w.endswith("s") else w


def canon(term, whole=False):
    """The term as everyone's spelling of it: lower case, no accents or marks,
    singular, synonyms joined. Empty when nothing is left. `whole` keeps the
    filler words that are half of a name, joined so nothing takes them apart."""
    s = unicodedata.normalize("NFKD", term.lower())
    s = "".join(c for c in s if not unicodedata.combining(c)).replace("'", "").replace("’", "")
    t = " ".join(_one(w) for w in re.findall(r"[^\W_]+", s))
    t = _SAME.sub(lambda m: SAME[m[1]], t)
    if whole:
        t = WHOLE.sub(lambda m: m[0].replace(" ", "_"), t)
    t = t.split()
    t = [w for w in t if w not in SMALL] or t
    return " ".join([w for w in t if w not in FILLER] or t)


# Real words a letter from a commoner one, which are not that one typed wrong.
KEEP = set("saloon sunday mousse health pantry kolsch hotspot cooked taverna indiana jamaica collar cheesy cubana americana".split()) | {
    "beer wall", "nj pizza", "chicken frie", "beet sandwich", "chocolate cafe", "pork bowl", "family deal", "family diner", "bag burger"}


def respell(count, often=10, least=30):
    """{rare spelling: common one}: a term a letter away from one at least
    `often` times as common is that one typed wrong."""
    index = {}
    for t, n in count.items():
        if n >= least and len(t) >= 6:
            for v in shorter(t[:40], 1):
                index.setdefault(v, []).append(t)
    out = {}
    for t, n in count.items():
        if len(t) < 6 or len(t) > 40 or t in KEEP or re.search(r"\d", t):
            continue
        near = {u for v in shorter(t, 1) for u in index.get(v, [])} - {t}
        near = [u for u in near if count[u] >= often * n and t[0] == u[0] and not re.search(r"\d", u)]
        if near:
            out[t] = max(near, key=lambda u: count[u])
    return out


def parts(term, known):
    """The term and every known term inside it, so "detroit pizza" is also pizza."""
    w = term.split()
    return [term] + [p for i in range(len(w)) for j in range(i + 1, len(w) + 1)
                     if (p := " ".join(w[i:j])) != term and p in known]
