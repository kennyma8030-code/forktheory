"""One line on a place, cut from its AI-written summary (summarize.py).

A summary is two to four sentences and a list row has room for about two short
lines of a card, so this takes the first sentence and ends it early, at a
point where what is left is still a sentence, still true, and says something
the card does not already show:

    Commenters mostly praise Huafeng in Chinatown, especially its crispy pork
    belly, char siu and roast duck, with several calling it on par with ...
    -> Commenters mostly praise Huafeng in Chinatown, especially its crispy
       pork belly, char siu and roast duck.

It only cuts. No word is added or changed, so the line says nothing the
summary does not. What it must not do is leave out the half that turns the
sentence round. A sentence that says opinion is divided keeps saying so, and
stops before it gives one side alone; one that gets to the place having closed
is not cut before it does.

That is how the older summaries read, and most of what follows is about them.
The short ones (place_summaries.summary_v1) open with the detail itself and
never speak of commenters, so their first sentence is already the line, and is
only cut when it is too long for a card (_plain).

Every place the sentence could end is listed (_ends) and the one nearest the
wanted length is taken (_cost), so a rule that refuses a bad ending costs that
ending and nothing else.
"""

import re

SHORT, LONG = 80, 115   # characters: a line between these fills a card's two lines
STRETCH = 145           # the most a line may have, where stopping sooner would say nothing or mislead
FLOOR = 40              # an ending before this leaves too little to say anything

# A full stop ends a sentence before a space and a capital, but not after an
# initial or an abbreviation (Mr. Bing, Friends & Co.), unless the next word
# is one the summaries begin a sentence with.
_STOP = re.compile(r"\.(?=\s+[\"'(]?[A-Z0-9]|\s*$)")
_ABBREVIATED = re.compile(r"\b(?:St|Mr|Mrs|Ms|Dr|Jr|Sr|No|vs|Ave|Blvd|Mt|Ft|Bros|Co|Inc|Ltd|[A-Z])$")
_OPENING = re.compile(r"\s+(?:Several|Many|Some|Most|One|Two|A few|A couple|Others|The|They|No|Regulars|Commenters"
                      r"|Criticism|Opinion|It|Overall|Among)\b|\s*$")

# Who a clause can be about ("and several say"), and what else one that
# answers the first half begins with ("but criticism is common").
_WHO = (r"(?:several|many|some|most|others?|a few|a couple|a number|a smaller|a sizable|a minority|one|two|both|people"
        r"|regulars|commenters|critics)\b")
_ANSWER = rf"(?:{_WHO}|(?:the|it|its|they|there|this|opinions?|criticisms?|complaints?|recommendations?|praise|reports?)\b)"
# Where a clause starts: what is before it stands without it. "But" and
# "though" only before a clause of their own, never inside one: "pricey, but
# worth it" must not become "pricey".
_CLAUSE = re.compile(
    r", (?=(?:with|which|who|where|especially|particularly|mainly|mostly|primarily|chiefly|notably|including|such as"
    r"|citing|calling|saying|praising|noting|describing|naming|highlighting|singling|recommending|according|for its|for the|thanks to|due to"
    r"|often|so|after|before|and (?:praise|recommend|call|say|name|note|often|regulars|that))\b)"
    rf"|, (?=(?:but|though|although|while|yet|however) {_ANSWER}|and (?:{_WHO}|(?:it|they|its|the) ))"
    rf"|(?<!,) (?=(?:and|while) {_WHO})"
    r"| (?=such as\b)|(?<!,) (?=and (?:praising|recommending|saying|calling|noting|describing|that|praise|recommend|call|say)\b)"
    r"|[:;] | (?=\()")
# Where one can end when no clause does: before a phrase about where or for whom.
_PHRASE = re.compile(r" (?=(?:as|for|because|since|over|when|in|near|on|at|with)\b)")

# A word that describes the next one, by its look: "its chewy, house-made
# udon" must not end at "chewy". The nouns below look like it and are not. One
# wrongly taken for describing costs an ending, and there is usually another.
_DESCRIBING = re.compile(
    r"(?:[\w'-]*(?:[^aeiou\W]y|ful|ous|ive|able|ible|less|ic|al|ed|ing|est|ier|ish|ese|style|made|grown|free|size|level"
    r"|range|priced|quality|value|school|end|key|term|the-top|the-radar)"
    r"|[A-Z]\w+(?:ian|ean|ican)|Thai|Greek|French|Creole|Cajun|Tex-Mex|German|Korean|Mexican|Indian|American|Detroit"
    r"|accommodating|amazing|authentic|best|better|big|casual|cheap|classic|clean|convenient|cool|cozy|cute|dark|decent"
    r"|deep|dense|different|divey|dry|elegant|excellent|extensive|fair|fast|fine|fresh|fun|good|gooey|great|handmade|hip"
    r"|homemade|hot|huge|inventive|juicy|kosher|laid-back|large|late-night|light|local|long|low-key|modern|moist|new"
    r"|nice|old|open|over-the-top|plain|playful|proper|quick|quiet|real|rich|robust|separate|silken|simple|single-origin"
    r"|small|smart|smooth|soft|solid|strong|sturdy|sweet|tender|thick|thin|tiny|unique|upscale|varied|vast|vegan|vegetarian|warm"
    r"|well-known|wide|wonderful|hidden-gem|halal|gluten|dairy|under-the-radar|consistent|affordable|reliable|elaborate"
    r"|under-seasoned|two-person|high-end|low-cost)$", re.I)
_NOUN = re.compile(
    r"(?:[\w'-]*(?:pastry|curry|turkey|gravy|jerky|patty|variety|quality|bakery|delivery|whiskey|whisky|brewery|creamery"
    r"|cherry|berry|dairy|honey|party|family|city|community|history|atmosphere|value|size|hospitality|consistency"
    r"|efficiency|company|country|rotisserie|brisket|bread|flatbread|cornbread|seaweed|salad|seafood|meal|oatmeal"
    r"|pudding|seasoning|setting|filling|topping|icing|frosting|dressing|stuffing|pairing|dining|seating|parking|evening"
    r"|morning|wedding|crab|garlic|music|olive|dive|drive|chive|dish|fish|catfish|shellfish|finish|radish|relish|garnish|vegetable|table|couscous|burrito|deal|special|ceiling|pricing"
    r"|broccoli|mezcal|crawl|festival|charcuterie|savory|jelly|candy|toffee|tasting|chai|focaccia|sibling))$", re.I)

# A clause that has said nothing yet where a cut would end it: "with the
# wings, fries and tofu named most often" is not "with the wings".
_UNFINISHED = re.compile(r", with (?!praise |complaints |criticism |recommendations )(?!.*\b[a-z]{2,}(?:ing|ed)\b)[^,]*$"
                         rf"|, with {_WHO}(?!.*\b[a-z]{{2,}}ing\b)[^,]*$"
                         r"|, wh(?:ich|o|ere) [^,]*$")
# What a comma leaves waiting for its noun or its verb: "calling the burgers,
# fries and shakes great", "but the ribs, brisket and sausage are dry".
_WAITING = re.compile(r"\b(?:an?|as|is|are|be) [\w'-]+$"
                      r"|\b(?:calling|finding|naming|making|calls?|say|saying|said|think|find|describing) (?:[\w'-]+ ){0,4}[\w'-]+$"
                      rf"|, (?:but|though|although|while|yet|however) (?!{_WHO})[^,]*$"
                      r"|\b(?:both|between|either) [^,]*$")
# But "calling the food delicious" is finished: the word describes what came
# before it, unless what came before is itself waiting ("calling its crispy").
_COMPLEMENT = re.compile(r"\b(?:calling|finding|calls?|find) (?:it|them|(?:the|its|their) [^.;:()]{3,70}?) (?:[a-z]+ly )?[\w'-]+$")
# A main verb that needs more than its object: "commenters describe Recess, a
# beer garden, as a patio spot".
_NEEDS = [(re.compile(rf"^(?:\w+ )*?[Cc]ommenters (?:\w+ly |most often |often )?{verbs}\b"), re.compile(rest))
          for verbs, rest in (
              (r"(?:describe|regard|treat|see|view|remember|name)", r"\bas\b|\bamong\b"),
              (r"(?:say|report|agree|note|find|think|feel)",
               r"\b(?:is|are|was|were|has|have|had|closed|moved|opened|offers|serves|makes|can|will|lost|remains|worth"
               r"|disappointing|overrated|overpriced|mediocre|bad|poor|average|solid|good|great)\b"),
              (r"(?:call|consider|rate|rank)", r"\b(?:one of|the best|a|an|among|overrated|great|good)\b(?!.*, an? [^,]*$)"))]
_DANGLING = re.compile(r"(?:(?<![\w-])(?:an?|the|of|with|and|or|for|to|in|on|at|by|from|its|their|as|is|are|was|like|that|than|very"
                       r"|more|both|especially|including|known|looking|used|such|well|same|not|it|if|even|just|only"
                       r"|mostly|mainly|often|particularly|also|so|too|most|be|has|have|do|go|when|where|who|which)|[,:;&/-])$", re.I)

_DIVIDED = re.compile(r"\b(?:divided|divisive|split|mixed|polari[sz]ed)\b")
# One side of a divided opinion, on its own, and the words that bring the other.
_ONE_SIDE = re.compile(rf"(?:[:;,] |\b(?:with|between|and|over whether) ){_WHO}|\bbetween\b|\bpraising\b")
_BOTH_SIDES = re.compile(r"\bothers\b|\bcritics\b|\bboth\b")
_CLOSED = re.compile(r"\b(?:closed|closing|closure|shut down|shuttered)\b")

# "Commenters widely praise Mano's in Ridgewood" repeats the card: the name,
# the area and a percentage. It takes one of these to say what for.
_LIKED = re.compile(r"^(?:\w+ )*?commenters (?:\w+ly |most often |often |repeatedly )*(?:praise|recommend|like|love|name|mention"
                    r"|enjoy|favor|favour|endorse|speak)\b", re.I)
_SAYS_WHY = re.compile(r"\b(?:for|as|because|especially|particularly|mainly|primarily|notably|calling|citing|praising|saying"
                       r"|describing|naming|highlighting|singling|noting|one of|among|say|call|worth|over)\b|, with |: "
                       r"|['’]s? (?:[A-Z\d$][\w$-]* )*(?!in\b|on\b|at\b|near\b|and\b|by\b|of\b|from\b|across\b)[a-z]")
# A second sentence that goes on from such a first one, about what is liked.
_GOES_ON = re.compile(r"^(?:Several|Many|Most|Regulars|People|They|Commenters|Praise|Favou?rites|Recommendations|Standouts"
                      r"|Popular|It is|It's|Its|The (?:most|praise|food|dishes|menu))\b")
_COMPLAINT = re.compile(r"\b(?:but|though|although|however|complain\w*|critici\w*|overpriced|overrated|mediocre|declin\w+|worse"
                        r"|bad|poor|disappoint\w*|closed|closing|not|no|less|negative)\b")


def _first_sentence(text):
    """The text up to its first full stop that ends a sentence, without it."""
    for stop in _STOP.finditer(text):
        if not _ABBREVIATED.search(text[:stop.start()]) or _OPENING.match(text[stop.end():]):
            return text[:stop.start()]
    return text


def _describes(head):
    """Whether the last word left is one waiting for the word it describes."""
    last = head.rsplit(" ", 1)[-1]
    return bool(_DESCRIBING.match(last)) and not _NOUN.match(last)


def _finished(head):
    """Whether a head ending in a describing word has already named what it
    describes."""
    before = head.rsplit(" ", 1)[0]
    return bool(_COMPLEMENT.search(head)) and not _describes(before) and not re.search(r"\b(?:the|its|their|and|or)$", before)


def _stands(head):
    """Whether what is left by a cut is whole: no open bracket or quotation,
    no clause begun and not finished, and no word waiting for the next."""
    return (head.count("(") == head.count(")") and head.count('"') % 2 == 0
            and not _DANGLING.search(head) and not _UNFINISHED.search(head)
            and all(rest.search(head) for verb, rest in _NEEDS if verb.search(head)))


def _ends(sentence, floor=FLOOR):
    """Every way to end the sentence early: before each clause, and at the
    first comma after one starts, which ends a list at its first item. Later
    commas are inside the list, where a full stop would leave "its slices,
    grandma pie.". A comma between describing words ("its chewy, house-made
    udon, broth") is not the end of the item, so the next one is tried."""
    out, starts = set(), [0]
    for m in _CLAUSE.finditer(sentence):
        out.add(m.start())
        starts.append(m.end())
    for start in starts:
        comma = sentence.find(", ", start)
        while comma > 0 and _describes(sentence[:comma]) and not _finished(sentence[:comma]):
            comma = sentence.find(", ", comma + 1)
        if comma > 0 and (_finished(sentence[:comma]) or not _WAITING.search(sentence[:comma])):
            out.add(comma)
    return [sentence[:at] for at in sorted(out) if at >= floor and _stands(sentence[:at])]


def _bare(line):
    """Whether a line says only that the place is liked."""
    return bool(_LIKED.match(line)) and not _SAYS_WHY.search(line, _LIKED.match(line).end())


def _cost(line):
    """How far a line is from what a card has room for; one that says only
    that the place is liked loses to any that says more."""
    n = len(line)
    return (100 if _bare(line) else 0) + (max(0, SHORT - n) if n < SHORT else 2 * max(0, n - LONG))


def _line(sentence):
    """The best line one sentence gives, without its full stop, or None when
    it has no place to stop short of STRETCH."""
    whole = [sentence] if len(sentence) <= STRETCH else []
    lines = _ends(sentence) + whole
    divided, closed = _DIVIDED.search(sentence), _CLOSED.search(sentence)
    if divided and divided.start() < LONG:
        # "Commenters are split on X" is short, and all there is to say.
        fair = [h for h in _ends(sentence, FLOOR // 2) if not _ONE_SIDE.search(h, divided.end())]
        fair += [h for h in whole if not _ONE_SIDE.search(h, divided.end()) or _BOTH_SIDES.search(h, divided.end())]
        lines = [h for h in fair if len(h) >= divided.end()] or whole or lines
    elif closed:
        # Past STRETCH it is an aside, usually about some other place.
        lines = [h for h in lines if closed.end() <= len(h)] or lines
    lines = [h for h in lines if len(h) <= STRETCH]
    if not lines or (_bare(min(lines, key=_cost)) and not divided):
        # No clause to end at, or only ones that say nothing: a phrase may.
        lines += [h for h in (sentence[:m.start()] for m in _PHRASE.finditer(sentence))
                  if FLOOR <= len(h) <= STRETCH and _stands(h) and not _describes(h) and not _WAITING.search(h)]
    return min(lines, key=_cost, default=None)


# The older summaries say whose view each thing is; the short ones never do.
_COMMENTERS = re.compile(r"\bcommenters?\b", re.I)
# What a cut must not leave behind: the other half of an argument, or the
# complaint that turns a sentence round.
_TURN = re.compile(r"\b(?:but|though|although|while|yet|however|some|others|a few|a couple|many|plenty|critics|detractors"
                   r"|skeptics|doubters|dissenters|fans|loyalists|or (?:just|merely|simply))\b", re.I)


# A first sentence that is only news of the place, not what it is like.
_STATUS = re.compile(r"\b(?:clos(?:ed|ing)|shut|mov(?:ed|ing)|relocated|reopened)\b", re.I)


def _plain(text, first):
    """The line for a short summary: its first sentence whole, with the second
    where the first says only that it closed or moved, and cut only when it is
    too long and what goes is one more thing rather than the other side."""
    said, only_status = first, len(first) < SHORT and "," not in first and _STATUS.search(first)
    if len(first) <= STRETCH and not only_status:
        return first
    if only_status:
        said = first + ". " + _first_sentence(text[len(first) + 1:].strip()).rstrip(" .")
        if len(said) <= STRETCH:
            return said.rstrip(" .")
    ends = [h for h in _ends(said) if len(h) <= STRETCH and not _TURN.search(said[len(h):])]
    # News of a place with both sides of an argument after it runs a line longer
    # than the rest: on its own it would say nothing of what is still open.
    return min(ends, key=_cost, default=said if len(said) <= STRETCH + 55 else first)


def cut(text):
    """The line for one summary, or None for no summary."""
    text = " ".join((text or "").split())
    if not text:
        return None
    first = _first_sentence(text)
    if not _COMMENTERS.search(text):
        return _plain(text, first.rstrip(" .")) + "."
    # "Commenters on r/FoodNYC praise": the page already says which city.
    line = _line(re.sub(r"^((?:\w+ )?[Cc]ommenters) on r/\w+ ", r"\1 ", first).rstrip(" ."))
    if line and _bare(line):
        # The next sentence often says what for: "Several call its square
        # slice the best in Queens." Only one that is all praise, as this is.
        then = _first_sentence(text[len(first) + 1:].strip())
        more = _line(then.rstrip(" .")) if _GOES_ON.match(then) else None
        if more and FLOOR <= len(more) and not _bare(more) and not _COMPLAINT.search(then):
            line = more
    if line:
        return line + "."
    short = first[:LONG].rsplit(" ", 1)[0].rstrip(" ,;:(")
    while _DANGLING.search(short) or _describes(short):
        short = short.rsplit(" ", 1)[0].rstrip(" ,;:(")
    return short + "…"
