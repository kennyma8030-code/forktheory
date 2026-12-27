"""What the notes on a mention say of how a place is, beyond its dishes and
descriptors: loud, packed, touristy, a tasting menu only, no seats, open until
two, no longer serving something.

The extraction's descriptors are what a place is known for, so "loud" stands
there eleven times for the whole of New York and "packed" never. The notes of
the same mentions ({about, text}, prompts_v6) say them six hundred and three
thousand times. Whoever asks for a quiet dinner needs to know it, so the job
that packs search's data reads every note once and keeps what is found as
words like any other (serving_search.Facts).

Read by pattern and not by a model: these are plain words, a note is one short
clause about one place, and what is counted is people, so that a misread one
decides nothing.
"""

import re

LOUD, QUIET, PACKED, EASY, TOURISTY, STUFFY = "loud", "quiet", "packed", "no wait", "touristy", "stuffy"
TASTING_ONLY, SIT_DOWN, NO_SEATS, CLOSES_EARLY = "tasting menu only", "sit down", "no seating", "closes early"
ALL_NIGHT, UNTIL, LACKS = "open 24 hours", "open until ", "does not have "
# What Meaning.heard counts ahead, from every mention: "too loud, never again"
# is evidence of loud, and the arrays a search goes over hold no mention that
# knocks its place.
KEPT = (LOUD, QUIET, PACKED, EASY, TOURISTY, STUFFY, TASTING_ONLY, SIT_DOWN, NO_SEATS, CLOSES_EARLY, ALL_NIGHT)

# (what it says, what the same words say after a "not").
_SAYS = [(says, other, re.compile(pattern)) for says, other, pattern in (
    (LOUD, QUIET, r"\b(?:loud|louder|noisy|noisier|deafening|(?:can ?no?t|cant|couldnt|hard to|impossible to) (?:really |even )?(?:hear|talk|have a conversation))\b"),
    (QUIET, LOUD, r"\b(?:quiet|quieter|quietest|calm|calmer|peaceful|serene|easy to (?:talk|chat|hear)|(?:can|could) (?:actually |really )?(?:hear|talk|have a conversation))\b"),
    (PACKED, EASY, r"\b(?:packed|jampacked|crowded|overcrowded|mobbed|slammed|swamped|crowds"
                   r"|(?:long|huge|crazy|massive|insane|big|endless|brutal|hour|hours|hour long) (?:\w+ )?(?:lines?|waits?|queues?)"
                   r"|lines? (?:is |are |was |were |can be |gets? |out |down |around )+(?:very |so |really |always |too )?(?:long|huge|crazy|insane|the (?:door|block|corner))"
                   r"|always (?:busy|full|a (?:line|wait))|(?:hard|difficult|tough|impossible) to (?:get (?:in|into|a (?:table|seat|reservation|res|booking|spot))|book|reserve))\b(?! with)"),
    (EASY, None, r"\b(?:no (?:waits?|lines?|crowds?|queues?)|(?:never|rarely|hardly ever|not) (?:too |that |very |as )?(?:crowded|busy|packed|full)|never (?:a|any|had a|had to) (?:wait|line)"
                 r"|walk(?:ed|s)? (?:right|straight) in|easy to (?:get (?:in|into|a (?:table|seat|reservation|res|spot))|book|walk in|reserve)|without (?:a |any )?(?:wait|waiting|line|reservation))\b"),
    (TOURISTY, None, r"\b(?:touristy|tourist traps?|(?:full|lots|filled|packed|crowded|mostly|mobbed) (?:of |with )?tourists?|for tourists)\b"),
    (STUFFY, None, r"\b(?:stuffy|pretentious|snobby|snobbish|snooty)\b"),
    (TASTING_ONLY, None, r"\b(?:(?:tasting|set|prix fixe|omakase)(?: menus?)? only|only (?:\w+ ){0,3}(?:a |the )?(?:tasting|prix fixe|set) menus?|only (?:a |the )?prix fixe|no a la carte)\b"),
    (SIT_DOWN, None, r"\b(?:sit ?down|table service|full service|waiters?|waitress|waitresses|wait staff|waitstaff)\b"),
    (NO_SEATS, None, r"\b(?:no (?:seating|seats|tables|chairs|indoor seating|place to sit|dine in)|nowhere to sit|standing room|stand(?:ing)? only"
                     r"|(?:take ?out|to go|carry ?out|pick ?up|delivery) only|only (?:does |do )?(?:take ?out|to go|carry ?out|pick ?up)|walk ?up window)\b"),
    (CLOSES_EARLY, None, r"\bcloses? (?:down )?(?:early|at (?:[2-8](?: ?30)?)(?: ?pm)?)\b(?! am)"),
    (ALL_NIGHT, None, r"\b(?:24 ?(?:hours?|hrs?|7)|all night|round the clock)\b"),
)]
# What turns one of them round when it stands within a few words before it.
_NOT = re.compile(r"\b(?:not|no|never|without|isnt|wasnt|arent|werent|doesnt|didnt|dont|wont|less|hardly|rarely|than|nor|if|avoid|hates?|instead of|non)(?: \w+){0,3} $")
# A time of night somebody names with a place: it is open then, or until then.
_NIGHT = re.compile(r"\b(?:(12|[1-4])(?: ?30)? ?am|(midnight))\b")
_NOT_OPEN = re.compile(r"\b(?:opens?|opened|opening|since|from|before it opens|baking|bakes) (?:at |around |by )?$")
# Nor is it, where the hour is that of the booking page or of years ago.
_OTHER_HOUR = re.compile(r"\b(?:reserv\w*|resy|book\w*|drops?|dropped|release[ds]?|online|slots?|days (?:out|ahead)|used to|until covid|before covid|pre covid|no longer|years ago|decades?)\b")
_LACKS = re.compile(r"\b(?:no longer (?:serves?|has|have|offers?|offered|makes?|sells?)|(?:does not|do not|doesnt|dont|didnt|did not) (?:serve|have|offer|make|sell|carry)"
                    r"|stopped (?:serving|making|offering|selling)|got rid of(?: the| their)?|no more)(?: any| a| an| the| their)? ((?:[a-z]+ ?){1,4})")


def _fold(text):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"['’]", "", text)).split())


def hears(notes):
    """What a mention's notes say of its place, as words. `notes` is the
    column as it is stored; a row whose notes have another shape says nothing."""
    out = {}
    for note in notes if isinstance(notes, list) else ():
        text = note.get("text") if isinstance(note, dict) else None
        if not isinstance(text, str):
            continue
        # Clause by clause, so that a "not" reaches no further than it does.
        for clause in re.split(r"[;,.:!?()]|\bbut\b|\bthough\b", re.sub(r"([ap])\.m\.", r"\1m", text.lower())):
            f = _fold(clause)
            then = _OTHER_HOUR.search(f)
            for says, other, pattern in _SAYS:
                m = pattern.search(f)
                if m is None or says == ALL_NIGHT and then:
                    continue
                if not _NOT.search(f[:m.start()]):
                    out[says] = True
                elif other:
                    out[other] = True
            m = _NIGHT.search(f)
            if m and not then and not _NOT_OPEN.search(f[:m.start()]) and not _NOT.search(f[:m.start()]):
                out[UNTIL + ("0" if m[2] or m[1] == "12" else m[1])] = True
            m = _LACKS.search(f)
            if m:
                out[LACKS + m[1].strip()] = True
    return list(out)
