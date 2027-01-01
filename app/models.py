"""Request and response shapes.

Aspect fields are Optional[float] everywhere and must stay that way. A missing
aspect is ABSENT, not 0.0 -- "nobody mentioned the service" and "the service
was mixed" are different answers, and collapsing them is the one thing
SPEC.md says must never happen. Pydantic will happily coerce None to 0.0 if
you let it, so the annotations are load-bearing.
"""

from datetime import date, datetime
from typing import Annotated, Any, Generic, Literal, Optional, TypeVar, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator

ASPECTS = ("food", "value", "service", "atmosphere", "wait")

# Whitelisted because they are interpolated into ORDER BY, where a bound
# parameter is not allowed. Nothing the caller types reaches the SQL.
SORTS = {
    "volume":     "l.decayed_volume desc nulls last",
    "share":      "l.volume_share desc nulls last",
    "momentum":   "l.momentum_sigma desc nulls last",
    "mentions":   "l.raw_mentions desc nulls last",
    "authors":    "l.distinct_authors desc nulls last",
    "longevity":  "l.months_active desc nulls last",
    "first_seen": "l.first_seen asc nulls last",
    "recent":     "l.last_seen desc nulls last",
    "food":       "l.food desc nulls last",
    "value":      "l.value desc nulls last",
    "service":    "l.service desc nulls last",
    "atmosphere": "l.atmosphere desc nulls last",
    "wait":       "l.wait desc nulls last",
    # v2 only: these columns exist on entity_leaderboard_v2 alone.
    "rank":          "l.rank_score desc nulls last",
    "recent_people": "l.recent_people desc nulls last",
    "sentiment":     "l.sentiment desc nulls last",
    "trend":         "l.trend_pct desc nulls last",
}
V2_SORTS = {"rank", "recent_people", "sentiment", "trend"}
# What each algorithm ranks by when the caller does not say.
DEFAULT_SORT = {"v1": "volume", "v2": "rank"}
SortKey = Literal[
    "volume", "share", "momentum", "mentions", "authors", "longevity",
    "first_seen", "recent", "food", "value", "service", "atmosphere", "wait",
    "rank", "recent_people", "sentiment", "trend",
]
# v1 is scoring.sql (decayed attention, symmetric sentiment); v2 is
# scoring_v2.sql (recent people, negatives 2x, standout-negative flag).
Algo = Literal["v1", "v2"]
AspectKey = Literal["food", "value", "service", "atmosphere", "wait"]
# recent, oldest and score order by the comment. The rest order by what the
# extractor read in it (queries.LEVEL_SORTS), for the dev view.
MentionSort = Literal["recent", "oldest", "score",
                      "overall", "taste", "value", "service", "atmosphere", "wait", "price"]
SortOrder = Literal["desc", "asc"]

T = TypeVar("T")


class LeaderboardQuery(BaseModel):
    """Validated leaderboard filters.

    There is no default ranking here beyond the sort key. A leaderboard is
    (sort x filters), not a fixed list, so the caller always says which one
    they want and the defaults only pick the least surprising starting point.
    """
    search: Optional[str] = Field(default=None, max_length=100)
    cuisine: Optional[str] = Field(default=None, max_length=100)
    borough: Optional[str] = Field(default=None, max_length=40)
    status: Optional[Literal["exact", "fuzzy", "unlisted", "unverified"]] = None
    descriptor: Optional[str] = Field(default=None, max_length=80)
    # A category, not a name: "omakase", "tasting menu", "french". Matched
    # against thread titles, the commenters' descriptors and dishes, and the
    # city's cuisine label.
    topic: Optional[str] = Field(default=None, max_length=80)
    algo: Algo = "v1"

    hide_chains: bool = True
    include_closed: bool = False
    rising: bool = False

    min_mentions: Optional[int] = Field(default=None, ge=0, le=100_000)
    min_authors: Optional[int] = Field(default=None, ge=0, le=100_000)

    min_food: Optional[float] = Field(default=None, ge=-1, le=1)
    min_value: Optional[float] = Field(default=None, ge=-1, le=1)
    min_service: Optional[float] = Field(default=None, ge=-1, le=1)
    min_atmosphere: Optional[float] = Field(default=None, ge=-1, le=1)
    min_wait: Optional[float] = Field(default=None, ge=-1, le=1)

    # None means the algorithm's own default (DEFAULT_SORT).
    sort: Optional[SortKey] = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class MentionQuery(BaseModel):
    aspect: Optional[AspectKey] = None
    negated: Optional[bool] = None
    firsthand: Optional[bool] = None
    include_deleted: bool = True
    # Words to find in the comments (queries.find_terms); None for all of them.
    q: Optional[str] = None
    sort: MentionSort = "recent"
    order: SortOrder = "desc"
    extraction: bool = False
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class Page(BaseModel, Generic[T]):
    """Envelope for every list endpoint.

    `total` is the count BEFORE limit/offset, so a client can page without
    guessing. There is deliberately no `rank` field: position is a property of
    a query, not of a restaurant, so it is computed per response by whoever
    renders it.
    """
    items: list[T]
    total: int
    limit: int
    offset: int


class AspectDetail(BaseModel):
    """One (entity, aspect) pair, with the workings shown.

    raw_mean is what the mentions actually said; aspect_score is that shrunk
    toward city_mean by the pseudo-count. Exposing all three lets the UI
    explain a number instead of asserting it.
    """
    aspect: str
    n_obs: int
    aspect_weight: Optional[float] = None
    raw_mean: Optional[float] = None
    city_mean: Optional[float] = None
    aspect_score: Optional[float] = None


class MomentumWindow(BaseModel):
    window_days: int
    sigma: Optional[float] = None
    recent_volume: Optional[float] = None
    baseline_volume: Optional[float] = None
    expected: Optional[float] = None
    fired: bool = False


class LeaderboardRow(BaseModel):
    entity_key: str

    # volume
    raw_mentions: Optional[int] = None
    decayed_volume: Optional[float] = None
    volume_share: Optional[float] = None

    # confidence
    distinct_authors: Optional[int] = None
    firsthand_mentions: Optional[int] = None
    negated_mentions: Optional[int] = None

    # momentum
    momentum_sigma: Optional[float] = None
    momentum_window_days: Optional[int] = None
    momentum_fired: Optional[bool] = None

    # longevity
    first_seen: Optional[datetime] = None
    last_seen: Optional[datetime] = None
    months_active: Optional[int] = None
    longest_gap_months: Optional[int] = None

    # aspects -- Optional is deliberate, see module docstring
    food: Optional[float] = None
    value: Optional[float] = None
    service: Optional[float] = None
    atmosphere: Optional[float] = None
    wait: Optional[float] = None

    # the official record, when the name matched one
    official_name: Optional[str] = None
    cuisine: Optional[str] = None
    boroughs: Optional[list[str]] = None
    is_chain: Optional[bool] = None
    closed: Optional[bool] = None
    location_count: Optional[int] = None

    # how confident we are that this name IS that restaurant
    status: Optional[str] = None
    fuzzy_match: Optional[str] = None
    fuzzy_score: Optional[float] = None

    # v2 only; None under algo=v1
    recent_people: Optional[int] = None
    recent_reach: Optional[float] = None
    opinion_people: Optional[int] = None
    strong_neg_people: Optional[int] = None
    strong_neg_share: Optional[float] = None
    top_neg_score: Optional[int] = None
    flagged: Optional[bool] = None
    sentiment: Optional[float] = None
    trend_pct: Optional[int] = None
    rank_score: Optional[float] = None
    # people in the last two years who mentioned it under the searched topic
    topic_people: Optional[int] = None


class SearchHit(BaseModel):
    entity_key: str
    display_name: Optional[str] = None
    raw_mentions: Optional[int] = None
    cuisine: Optional[str] = None


class Spelling(BaseModel):
    """A typed name that resolved into this entity, and how it got there."""
    entity_key: str
    method: str
    score: Optional[float] = None
    mentions: Optional[int] = None


# The rating (scoring.sql, section 8). v6's categories, which are not the
# legacy aspects: "taste" is the food.
# The tuples are read off the Literals (get_args flattens nested ones), so a
# value added to a Literal reaches the whitelists without a second list.
RatingCategory = Literal["taste", "value", "service", "atmosphere", "wait"]
RATING_CATEGORIES = get_args(RatingCategory)
# Each board ranks by one value and filters on the rest; no composite score.
# top, popular and gems rank on the overall rating; the rest on a category's.
OverallBoard = Literal["top", "popular", "gems"]
OVERALL_BOARDS = get_args(OverallBoard)
RatingBoard = Literal[OverallBoard, RatingCategory]
Badge = Literal["consensus", "overhyped_mixed", "hidden_gem"]
# Which voices to list behind a rating (/voices).
#   pos, neg, neutral   latest stated opinions; opinions = pos and neg together
#   superlative         pos at level 2
#   endorse             recommenders whose latest word is a bare endorse
#   recommenders        people whose latest word is a stated pos, or a bare
#                       endorse when their latest stated opinion is not a knock
#   all                 every person, by their latest word
# With a category only the stated ones and all apply: a category has no bare
# endorsements.
CategoryVoiceFilter = Literal["pos", "neg", "neutral", "opinions", "all"]
CATEGORY_VOICE_FILTERS = get_args(CategoryVoiceFilter)
VoiceFilter = Literal[CategoryVoiceFilter, Literal["superlative", "endorse", "recommenders"]]
VOICE_FILTERS = get_args(VoiceFilter)


class CategoryRating(BaseModel):
    """One category's rating: each person's latest stated level, by sign."""
    pos: int
    neg: int
    neutral: int
    pct_pos: Optional[float] = None   # None when nobody was positive or negative
    lb: Optional[float] = None        # Wilson lower bound of pct_pos
    rankable: bool                    # pos + neg >= min_category_rated


class Rating(BaseModel):
    """How much the sub likes a place, apart from how many bring it up.

    Counts are people over the window, which is all time while window_days
    is 0. pos, neg, neutral and superlative
    count each person's latest STATED opinion and make the rating; a bare
    endorse never changes it. recommenders, the volume axis, counts people
    whose latest word (stated or endorse) is a stated pos, or a bare endorse
    from someone whose latest stated opinion is not a knock: a detractor who
    later only names the place has not changed their mind. So recommenders
    is not pos + endorse -- someone who praised a place and later only named
    it is one pos and one recommender.
    """
    window_days: int
    pos: int
    neg: int
    neutral: int
    endorse: int                      # recommenders whose latest word is a bare endorse
    superlative: int                  # latest stated level 2: called it the best
    recommenders: int                 # see above
    pct_pos: Optional[float] = None   # pos / (pos + neg)
    lb: Optional[float] = None        # Wilson lower bound of pct_pos
    # 1 - pct_pos, kept for compatibility: the complaint share of the same
    # people, the ones /voices?voice=opinions lists. Not stored.
    neg_share: Optional[float] = None
    rankable: bool                    # pos + neg >= min_rated
    busy: bool
    badge: Optional[Badge] = None
    last_voice: Optional[datetime] = None
    categories: dict[str, CategoryRating] = Field(default_factory=dict)


class RatingLines(BaseModel):
    """The settings and the percentile cut-offs the badges were made with,
    so a client can say what "busy" or "hidden gem" meant at this rebuild."""
    window_days: int
    z: float
    min_rated: int
    min_category_rated: int
    busy_pct: float
    share_pct: float
    gem_pct: float
    busy_line: Optional[int] = None    # recommenders at or above this are busy
    share_line: Optional[float] = None  # median lb
    gem_line: Optional[float] = None   # lb a non-busy place needs to be a gem


class PlaceSummary(BaseModel):
    """One to three sentences by a model on what the sub says about a place,
    written from the `comment_count` comments actually sent to the model (the
    busiest places have more qualifying comments than that). Show it as AI-written."""
    text: str
    comment_count: Optional[int] = None
    written_at: Optional[datetime] = None


class Location(BaseModel):
    """One location of a place (app/geo.py). `address` is the licence's
    street address as the city writes it."""
    lat: float
    lng: float
    address: Optional[str] = None
    borough: Optional[str] = None


class Looked(BaseModel, Generic[T]):
    """One detail as it was read on `source_url` at `checked_at`: a fact from
    another website, which goes out of date, so it is shown with both.
    `branch_address` is the one location it is true of, null where the place
    has no branches to tell apart."""
    value: T
    source_url: str
    checked_at: datetime
    branch_address: Optional[str] = None


class ResearchedDetails(BaseModel):
    """What was looked up on a restaurant's own site, each part null when it
    was not found. `price_tier` ($ to $$$$) is a usual main dish's price from
    a menu, not what commenters say of the prices. `hours` has mon to sun, each a
    list of HH:MM-HH:MM: empty when shut that day, ending at 24:00, or earlier
    than it starts when that is after midnight."""
    website: Optional[Looked[str]] = None
    phone: Optional[Looked[str]] = None
    price_tier: Optional[Looked[str]] = None
    hours: Optional[Looked[dict[str, list[str]]]] = None
    dishes: Optional[Looked[list[str]]] = None


class RestaurantDetail(BaseModel):
    entity_key: str
    summary: LeaderboardRow
    # None when nobody voiced an opinion or recommendation in the window.
    rating: Optional[Rating] = None
    # None for the many places without a summary (and where the table is absent).
    place_summary: Optional[PlaceSummary] = None
    # None for a place nobody looked up (and where the table is absent).
    researched: Optional[ResearchedDetails] = None
    aspects: list[AspectDetail]
    momentum: list[MomentumWindow]
    spellings: list[Spelling]
    addresses: Optional[list[dict[str, Any]]] = None
    # Where the map can put it, the pinned location first; empty when unknown.
    locations: list[Location] = Field(default_factory=list)
    top_dishes: list[dict[str, Any]] = Field(default_factory=list)
    top_descriptors: list[dict[str, Any]] = Field(default_factory=list)
    neighborhoods: list[dict[str, Any]] = Field(default_factory=list)


class SimilarReason(BaseModel):
    """One thing two places are both described by. `here` is the word said of
    the place that was asked about and `there` the word said of the match: the
    same word, or two that mean nearly the same."""
    here: str
    there: str


class SimilarPlace(BaseModel):
    """A place people describe the way they describe the one asked about, as
    much of it as a card shows. There is no number for how alike they are:
    the order is that, and `reasons` say why."""
    entity_key: str
    name: str
    cuisine: Optional[str] = None
    area: Optional[str] = None          # its neighborhood, else its borough
    location: Optional[Location] = None
    pct: Optional[int] = None           # percent positive; None with too few voices
    reasons: list[SimilarReason]


class ReplyTo(BaseModel):
    """What a comment answers: the post that opened its thread, or somebody's
    comment in it. `gone` when that was deleted from Reddit since, and then
    nothing else of it is given."""
    kind: Literal["post", "comment"]
    gone: bool = False
    author: Optional[str] = None
    created_utc: Optional[datetime] = None
    title: Optional[str] = None     # posts only
    body: Optional[str] = None      # null for a post that is only a title or a link


class Mention(BaseModel):
    """One piece of evidence. `permalink` is None when the comment was deleted
    from Reddit -- the UI must never link something that 404s (SPEC.md,
    Non-negotiable)."""
    mention_id: int
    comment_id: str
    restaurant_raw: str
    typed_key: str
    aspects: Optional[dict[str, Optional[float]]] = None
    dishes: Optional[list[Any]] = None
    descriptors: Optional[list[Any]] = None
    expensiveness: Optional[float] = None
    is_firsthand: Optional[bool] = None
    is_negated: bool = False
    neighborhood_hint: Optional[str] = None
    author: Optional[str] = None
    score: Optional[int] = None
    controversiality: Optional[int] = None
    created_utc: Optional[datetime] = None
    body: Optional[str] = None
    permalink: Optional[str] = None
    was_deleted_later: bool = False
    thread_id: Optional[str] = None
    thread_title: Optional[str] = None
    # Null when what it answers was never stored, and from /standout-negatives.
    reply_to: Optional[ReplyTo] = None
    # Set only by /voices: what this mention counted as (pos, neg, neutral,
    # endorse) and the level it carried (overall, or the category's).
    voice: Optional[str] = None
    level: Optional[int] = None
    # Whether the comment is for or against the place (queries.SAID_SQL), on
    # /mentions and /voices. Null when it only names the place, when an older
    # prompt wrote the row, and where the database has no v6 columns.
    said: Optional[Literal["positive", "negative", "neutral", "recommendation"]] = None
    # Only with ?extraction=true: this row as the v6 extractor filled it,
    # null for a row an older prompt wrote. A plain dict, like
    # ExtractionGroup's mentions: an inspection view, where a column added
    # later should show up without a model change.
    extraction: Optional[dict[str, Any]] = None

    # The SQL already nulls a jsonb column of the wrong shape
    # (queries.MENTION_COLUMNS). These hold the same line for any query that
    # does not go through it, because one malformed row 500ing a whole page
    # of evidence is worse than that row showing no tags.
    @field_validator("dishes", "descriptors", mode="before")
    @classmethod
    def _list_or_none(cls, v):
        return v if isinstance(v, list) else None

    @field_validator("aspects", mode="before")
    @classmethod
    def _aspects_or_none(cls, v):
        if not isinstance(v, dict):
            return None
        # A non-numeric score is unmeasured, never 0.0 (module docstring).
        return {k: (float(x) if isinstance(x, (int, float)) and not isinstance(x, bool)
                    else None)
                for k, x in v.items()}


class SimilarEvidence(BaseModel):
    """The comments behind one match's reasons, in the reasons' order: what was
    said of the place asked about, and what was said of the match."""
    here: list[Mention]
    there: list[Mention]


class FacetValue(BaseModel):
    name: str
    n: int


class Facets(BaseModel):
    cuisines: list[FacetValue]
    boroughs: list[FacetValue]
    statuses: list[FacetValue]
    descriptors: list[FacetValue]


class HoodGroup(BaseModel):
    """One part of the city and its neighborhoods, most places first. `area`
    is "" for a city whose parts are not worth grouping by."""
    area: str
    hoods: list[FacetValue]


class City(BaseModel):
    """A city with a board: its subreddit is what every other route takes as
    `?subreddit=`, and the names are for a picker to show."""
    subreddit: str
    name: str                 # "Los Angeles"
    short: str                # as a commenter writes it: "LA"
    home: bool                # the one a request without ?subreddit= means
    places: int               # rows on its leaderboard
    # Mean percent positive among its rated places: "overall" and each
    # rating category that has any. What a percentage is coloured against.
    averages: dict[str, float] = Field(default_factory=dict)


class Stats(BaseModel):
    mentions: int
    entities: int
    comments: int
    extracted: int
    threads: int
    models: Optional[str] = None
    newest_comment: Optional[datetime] = None


class Health(BaseModel):
    status: str
    database: bool
    views_populated: dict[str, bool]
    leaderboard_rows: Optional[int] = None
    detail: Optional[str] = None


class ImageOut(BaseModel):
    entity_key: str
    status: str                      # found | none
    url: Optional[str] = None
    source: Optional[str] = None
    # The upstream id behind the match (a Wikidata QID), so a wrong picture is
    # traceable to the entity that produced it rather than merely replaced.
    source_ref: Optional[str] = None
    attribution: Optional[str] = None
    license: Optional[str] = None
    source_url: Optional[str] = None
    fetched_at: Optional[datetime] = None


class AliasIn(BaseModel):
    """A human decision about identity.

    Set resolved_key == entity_key to mean "never merge this one" -- the
    cote / cote wine bar case word_similarity scores at a confident 1.00 and
    is simply wrong about (schema.sql, alias_overrides).
    """
    entity_key: str = Field(min_length=1, max_length=200)
    resolved_key: str = Field(min_length=1, max_length=200)
    note: Optional[str] = Field(default=None, max_length=500)


class AliasOut(BaseModel):
    subreddit: str
    entity_key: str
    resolved_key: str
    note: Optional[str] = None
    created_at: Optional[datetime] = None


class UnresolvedRow(BaseModel):
    entity_key: str
    mentions: int
    distinct_authors: Optional[int] = None
    threads: Optional[int] = None
    status: Optional[str] = None
    fuzzy_match: Optional[str] = None
    fuzzy_score: Optional[float] = None


class JobAccepted(BaseModel):
    job: str
    started: bool
    detail: Optional[str] = None


LedgerCategory = Literal["top", "gems", "rising"]
LedgerWindow = Literal[7, 14, 30, 90, 180, 365]
LedgerNeed = Literal["food", "value", "atmosphere", "service", "wait"]
# A price as looked up from a menu, and what people go to a place for
# (queries.GOODS).
PriceTier = Literal["$", "$$", "$$$", "$$$$"]
Good = Literal["drinks", "date"]
# The aspect a place does badly on.
LedgerFlaw = Literal["food", "value", "service", "atmosphere", "wait"]
# v1 is scoring.sql; v2 is scoring_v2.sql (recent people, negatives 2x,
# standout-negative flag). Both are built by refresh.py.
Algo = Literal["v1", "v2"]


class LedgerAspects(BaseModel):
    # Optional for the same reason as everywhere else: absent is not 0.0.
    food: Optional[float] = None
    value: Optional[float] = None
    service: Optional[float] = None
    atmosphere: Optional[float] = None
    wait: Optional[float] = None


class LedgerItem(BaseModel):
    """One ranked row. `series` and `previous_series` are the same length,
    oldest bucket first, so a client can draw both on one x axis."""
    entity_key: str
    name: str
    cuisine: Optional[str] = None
    borough: Optional[str] = None
    boroughs: Optional[list[str]] = None
    # The one ?hood= filters by, where the place has it (app/hoods.py);
    # otherwise whatever its commenters say most.
    neighborhood: Optional[str] = None
    # One line cut from the place's AI-written summary (app/brief.py), null
    # for a place without one. Show it as AI-written, like the summary.
    brief: Optional[str] = None
    # "$" to "$$$$", looked up from a menu (restaurant_details); null for a
    # place nobody looked up.
    price_tier: Optional[str] = None
    current: int
    previous: int
    change_pct: Optional[int] = None
    series: list[int]
    previous_series: list[int]
    total_mentions: int
    distinct_authors: Optional[int] = None
    aspects: LedgerAspects
    sentiment: Optional[float] = None
    # v2 only; None under v1
    people: Optional[int] = None              # distinct commenters in the window
    flagged: Optional[bool] = None
    strong_neg_people: Optional[int] = None   # last two years
    strong_neg_share: Optional[float] = None  # of recent, upvote-weighted opinion
    # The rating over its own fixed window (rating_params.window_days), the
    # same under every algo and ledger window. None when nobody voiced an
    # opinion or recommendation in that window.
    rating: Optional[Rating] = None
    # Where the map pins it, and how many locations the name has. None and 0
    # for a place with no known coordinates, which stays in the list unpinned.
    location: Optional[Location] = None
    location_count: int = 0


class FeedPlace(BaseModel):
    """A restaurant a comment names, with what a card and a pin show of it.
    `pct` is null for a place with too few voices to show a percentage."""
    key: str
    name: str
    cuisine: Optional[str] = None
    neighborhood: Optional[str] = None
    pct: Optional[int] = None
    location: Optional[Location] = None


class FeedItem(BaseModel):
    """One post or comment in the stream. `cursor` is opaque: pass it back as
    before= for older items or after= for newer ones. `title` is the post's
    own title for a post, and the thread it is in for a comment."""
    kind: Literal["post", "comment"]
    id: str
    cursor: str
    author: Optional[str] = None
    score: Optional[int] = None
    created_utc: datetime
    body: str
    permalink: Optional[str] = None
    was_deleted_later: bool = False
    title: Optional[str] = None
    num_comments: Optional[int] = None        # posts only
    places: list[FeedPlace]


class Feed(BaseModel):
    items: list[FeedItem]


class Ledger(BaseModel):
    category: LedgerCategory
    window_days: int
    bucket_days: int
    # Every filter these rows were ranked under, echoed back, so a client can
    # tell a stale list from a current one and never show one under the
    # other's heading.
    algo: Algo = "v1"
    topic: Optional[str] = None
    cuisine: Optional[str] = None
    borough: Optional[str] = None
    needs: list[str] = Field(default_factory=list)
    flaws: list[str] = Field(default_factory=list)
    # The map area the rows were kept to, [west, south, east, north]; null
    # for the whole city.
    bbox: Optional[list[float]] = None
    # The neighborhood the rows were kept to, as it was asked for.
    hood: Optional[str] = None
    # What else they were kept to (app/narrow.py).
    price: Optional[str] = None
    open_now: bool = False
    goods: list[str] = Field(default_factory=list)
    # The number of places that match, on every page, a page past the end
    # included.
    total: int
    limit: int = 50
    offset: int = 0
    items: list[LedgerItem]


class Board(BaseModel):
    """A board ranked by the rating (/api/boards). Items are ledger rows with
    `rating` always set; `window_days` is only the window their counts and
    series cover, never what they were ranked on (that is lines.window_days)."""
    board: RatingBoard
    window_days: int
    bucket_days: int
    cuisine: Optional[str] = None
    borough: Optional[str] = None
    needs: list[str] = Field(default_factory=list)
    # As on Ledger: the map area and the neighborhood the rows were kept to,
    # each null for none.
    bbox: Optional[list[float]] = None
    hood: Optional[str] = None
    price: Optional[str] = None
    open_now: bool = False
    goods: list[str] = Field(default_factory=list)
    lines: RatingLines
    total: int
    limit: int
    offset: int
    items: list[LedgerItem]


class ExtractionGroup(BaseModel):
    """The mentions one prompt wrote for one item. Each mention is a plain
    dict of the mentions columns: this is an inspection view, and a column
    added later should show up without a model change."""
    prompt_hash: str
    label: str
    created_at: datetime
    mentions: list[dict[str, Any]]


class ExtractionState(BaseModel):
    """The item's latest v6 read, as far as a public page is told: when,
    whether it failed, whether it was under the prompt being shown, and
    whether the item is in a batch now with its answer still to come.
    Typed, unlike the mentions, so the cursor's other columns (the error
    text, cost, model, attempts) cannot reach the response by being added
    to a query."""
    extracted_at: Optional[datetime] = None
    failed: bool = False
    this_prompt: bool = True
    pending: bool = False


class ExtractionView(BaseModel):
    item_id: str
    groups: list[ExtractionGroup]
    # Null when v6 never queued the item.
    state: Optional[ExtractionState] = None


# Search (app/search.py).
SearchFilterType = Literal["cuisine", "area", "restaurant", "price", "hours", "diet", "chain", "tag"]


class SearchFilter(BaseModel):
    type: SearchFilterType
    value: str                    # as the vocabulary shows it: "Italian", "west village"


class SearchParse(BaseModel):
    """What the query was understood to mean, so the page can show it and a
    reader can see why a place is or is not there."""
    search_text: str              # matched against the meaning of comments; may be empty
    include: list[SearchFilter]
    exclude: list[SearchFilter]
    ignored: list[str]            # things to leave out that named nothing known
    no_data: list[str]            # price, hours, ...: asked about, not held here
    hard: bool                    # a question more than a search
    similar: Optional[str] = None   # the entity key of the place asked for something like


class SearchItem(BaseModel):
    """One place in a search. `people` is the number it was ranked by, and
    `comments` are among the ones it counts: there is no other score.

    `comment_count` is how many comments the count counts and `mention_ids`
    names them in the order shown, one mention per comment; `comments` are
    the first of them, and the rest are read from /api/search/comments, so
    the number always opens in full. A text match (semantic text) names only
    the first of its comments, since a common word is in thousands; the ones
    past `mention_ids` are read from /api/search/matched with the response's
    `matched`. Both are null when `people` is the board's own count
    (ranked_by people): there the place's page lists everyone who brought
    it up."""
    entity_key: str
    name: str
    cuisine: Optional[str] = None
    borough: Optional[str] = None
    neighborhood: Optional[str] = None
    # ranked_by matching_people: different people with a matching comment
    # among the nearest read. ranked_by people: everyone who brought it up.
    people: int
    total_people: Optional[int] = None
    best_similarity: Optional[float] = None
    comment_count: Optional[int] = None
    mention_ids: Optional[list[int]] = None
    comments: list[Mention]
    # As LedgerItem's. Only with the board's own count (ranked_by people).
    brief: Optional[str] = None
    # Where the map pins it, as on a ledger row; None when it has no known
    # coordinates, and the place stays in the list unpinned.
    location: Optional[Location] = None


class SearchMatched(BaseModel):
    """What a text match looked for: the words, and how many of them a
    counted comment uses. Fewer than all of them when no comment in the city
    used every one. Sent back to /api/search/matched to read the comments an
    answer did not name."""
    words: list[str]
    need: int


class SearchResponse(BaseModel):
    query: str
    mode: Literal["fast", "full"]
    # True on a mode=fast answer the vocabulary could not fully explain:
    # ask again with mode=full for the model's reading.
    needs_model: bool
    source: Literal["vocabulary", "model", "cache", "unparsed", "fallback"]
    parse: SearchParse
    # ok: the text was matched by meaning. text: it could not be, and its
    # words were matched as text instead. unavailable: it could not be, and
    # its words were not matched either (it held none, or the database was
    # too slow to be asked twice), so the list is the board. none: no text.
    semantic: Literal["ok", "text", "none", "unavailable"]
    matched: Optional[SearchMatched] = None   # only with semantic text
    ranked_by: Literal["matching_people", "people"]
    total: int                    # places before `limit`
    items: list[SearchItem]
    notes: list[str]              # plain sentences for the reader


# ---- A signed-in person's own places (app/routers/me.py) ----

# The extraction's five levels (prompts_v6): -2 bad, -1 poor, 0 fine,
# 1 good, 2 great. For the wait, 2 is a short one.
Level = Annotated[int, Field(ge=-2, le=2)]


class MyRatings(BaseModel):
    """What one person made of a place. The same things the subreddit's
    rating is split into, so the two can be read side by side. Null is "did
    not say", which is not the same as the middle level."""
    model_config = ConfigDict(extra="forbid")

    overall: Optional[Level] = None
    taste: Optional[Level] = None
    value: Optional[Level] = None
    service: Optional[Level] = None
    atmosphere: Optional[Level] = None
    wait: Optional[Level] = None


class MyPlaceIn(BaseModel):
    """A place as its keeper wants it kept. It replaces what was there."""
    model_config = ConfigDict(extra="forbid")

    status: Literal["been", "want"]
    visited_on: Optional[date] = None
    ratings: MyRatings = MyRatings()
    # A few words about the visit, for the reader alone (mine.MAX_NOTE).
    note: Optional[str] = Field(None, max_length=500)


class MyPlace(BaseModel):
    """One kept place. `entity_key` is the key it resolves to today, which
    opens it like any other place while `on_board` is true. `pct` is the
    subreddit's percent positive, where it has one."""
    entity_key: str
    name: str
    cuisine: Optional[str] = None
    location: Optional[Location] = None
    pct: Optional[int] = None
    on_board: bool
    status: Literal["been", "want"]
    visited_on: Optional[date] = None
    ratings: MyRatings
    note: Optional[str] = None
    # When the place was first kept, on either list: the lists' "Date added".
    created_at: datetime
    updated_at: datetime


class CollectionPlaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_key: str = Field(min_length=1, max_length=200)
    # Why it is there, or what to order. Read by whoever has the link.
    note: str = Field("", max_length=200)


class CollectionIn(BaseModel):
    """A collection as its owner wants it. It replaces what was there."""
    model_config = ConfigDict(extra="forbid")

    name: str = Field("", max_length=60)
    about: str = Field("", max_length=200)
    places: list[CollectionPlaceIn] = Field(default_factory=list, max_length=200)


class CollectionPlace(BaseModel):
    """A restaurant in a collection, with what the board says of it now.
    `entity_key` and `on_board` are as in MyPlace."""
    entity_key: str
    name: str
    cuisine: Optional[str] = None
    neighborhood: Optional[str] = None
    location: Optional[Location] = None
    pct: Optional[int] = None
    on_board: bool
    note: str


class Collection(BaseModel):
    """Restaurants somebody put together. Says nothing of who: a link is
    passed on further than its owner meant, and their address is all the site
    knows them by. `own` and `saved` are about whoever is asking."""
    id: str
    subreddit: str
    name: str
    about: str
    places: list[CollectionPlace]
    own: bool
    saved: bool
    created_at: datetime


class Me(BaseModel):
    """Who the page is talking to. `sign_in` is whether this site has
    sign-in at all; without it nothing can be kept and the page says nothing
    about keeping."""
    sign_in: bool
    email: Optional[str] = None
    # Their Google account's picture, as an address the page loads it from.
    picture: Optional[str] = None


class Account(BaseModel):
    """What the account page shows beyond the address. `since` is when the
    person first kept a place; null while they keep nothing."""
    since: Optional[datetime] = None
