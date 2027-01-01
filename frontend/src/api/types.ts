export type AspectKey = "food" | "value" | "service" | "atmosphere" | "wait";
export type Category = "top" | "gems";
export type WindowDays = 7 | 14 | 30 | 90 | 180 | 365;
export type Need = "food" | "value" | "atmosphere" | "service" | "wait";
/** A price as looked up from a menu. */
export type Price = "$" | "$$" | "$$$" | "$$$$";
/** What people go to a place for. */
export type Good = "drinks" | "date";
/** An aspect a place does badly on: the bottom tenth of scored places. */
export type Flaw = AspectKey;
/** A row of /api/names: [key, name|null, cuisine, borough, mentions, aliases|null, flags, percent|null, neighborhood|null].
 *  name is null when it is just the key in title case; flags: 1 chain, 2 closed. */
export type NameRow = [string, string | null, string | null, string | null, number, string[] | null, number, number | null, string | null];
/** A row of /api/ledger/pins and /api/boards/pins: [position, key, name, lat, lng, percent, cuisine].
 *  percent is the place's percent positive, or null with too few voices; cuisine is its
 *  cuisine label or null (both absent from an older API).
 *  position is the place's number in the list, counted over every place of
 *  it, with coordinates or without. */
export type PinRow = [number, string, string, number, number, (number | null)?, (string | null)?];
/** An ordering by what the extractor read in the comment, for the dev view. */
export type LevelSort = "overall" | "taste" | "value" | "service" | "atmosphere" | "wait" | "price";
/** The API's mention orderings: score is Reddit upvotes, recent and oldest are post time. */
export type CommentSort = "score" | "recent" | "oldest" | LevelSort;
/** Which end of a level sort comes first; the other sorts name their own direction. */
export type SortOrder = "desc" | "asc";
/** How a list of comments is asked for. `extraction` adds each row's extraction (the dev view). */
export interface CommentQuery {
  sort: CommentSort;
  order?: SortOrder;
  extraction?: boolean;
  /** Only comments containing every word of this (lib/find.ts). */
  q?: string;
}
/** Which scoring ranks the ledger: v1 is the original, v2 the new one
 *  (recent people, bad experiences count double, standout-complaint flag). */
export type Algo = "v1" | "v2";

// null means nobody rated it, which is not the same as a middling score.
export type Aspects = Record<AspectKey, number | null>;

export interface LedgerItem {
  entity_key: string;
  name: string;
  cuisine: string | null;
  borough: string | null;
  boroughs: string[] | null;
  neighborhood: string | null;
  current: number;
  previous: number;
  change_pct: number | null;
  series: number[];
  previous_series: number[];
  total_mentions: number;
  distinct_authors: number | null;
  aspects: Aspects;
  sentiment: number | null;
  // New ranking only; null under the original.
  people: number | null;
  flagged: boolean | null;
  strong_neg_people: number | null;
  strong_neg_share: number | null;
  // Over the rating's own fixed window, whatever the ledger window is. null
  // when nobody voiced an opinion or recommendation in it.
  rating?: Rating | null;
  // Where the map pins it (app/geo.py): null when no coordinates are known,
  // and then the place is listed without a pin.
  location?: Location | null;
  location_count?: number;
  /** One short line on the place, cut from its summary; null without one. */
  brief?: string | null;
  /** "$" to "$$$$" from a menu; null for a place nobody looked up. */
  price_tier?: string | null;
}

/** One location of a place. `address` is as the city's licence writes it, in capitals. */
export interface Location {
  lat: number;
  lng: number;
  address: string | null;
  borough: string | null;
}

export interface LedgerResponse {
  category: Category;
  window_days: WindowDays;
  bucket_days: 1 | 7;
  // Every filter the rows were ranked under, echoed so a stale list can be
  // told from a current one (lib/fresh.ts).
  algo: Algo;
  topic: string | null;
  cuisine: string | null;
  borough: string | null;
  needs: Need[];
  flaws: Flaw[];
  price: Price | null;
  open_now: boolean;
  goods: Good[];
  /** The map's area the rows were kept to, [west, south, east, north]; null for the whole city. */
  bbox: number[] | null;
  total: number;
  items: LedgerItem[];
}

/** A city with a board. `subreddit` is what the page's ?subreddit= takes. */
export interface City {
  subreddit: string;
  name: string;
  short: string;
  home: boolean;
  places: number;
  /** Mean percent positive among its rated places, 0 to 100: "overall" and
   *  each rating category that has any. Absent from an older API. */
  averages?: Record<string, number>;
}

export interface FacetValue {
  name: string;
  n: number;
}

/** The neighborhoods a city's lists can be kept to, under the borough (or
 *  other area) they are in; a city with none worth grouping by has one group
 *  named "" (/api/neighborhoods). Most places first. */
export interface HoodGroup {
  area: string;
  hoods: FacetValue[];
}

export interface Facets {
  cuisines: FacetValue[];
  boroughs: FacetValue[];
  statuses: FacetValue[];
  descriptors: FacetValue[];
}

export interface AspectDetail {
  aspect: string;
  n_obs: number;
  aspect_score: number | null;
  raw_mean: number | null;
  city_mean: number | null;
}

export interface RestaurantSummary {
  entity_key: string;
  official_name: string | null;
  cuisine: string | null;
  boroughs: string[] | null;
  raw_mentions: number | null;
  distinct_authors: number | null;
  food: number | null;
  value: number | null;
  service: number | null;
  atmosphere: number | null;
  wait: number | null;
  // From the city's own record of the place; null when the name matched none.
  is_chain: boolean | null;
  closed: boolean | null;
  location_count: number | null;
}

export interface PlaceSummary {
  text: string;
  comment_count: number | null;
  written_at: string | null;
}

/** One detail as it was read on `source_url` at `checked_at`. Text from another
 *  website: a link in it is checked again where it is made (lib/details.ts). */
export interface Looked<T> {
  value: T;
  source_url: string;
  checked_at: string;
  /** The one location it is true of; null where there are no branches to tell apart. */
  branch_address: string | null;
}

export type Weekday = "mon" | "tue" | "wed" | "thu" | "fri" | "sat" | "sun";
/** "11:00-22:00" ranges for each day, none when it is shut. An end can be
 *  "24:00", or earlier than the start when it is after midnight. */
export type Week = Record<Weekday, string[]>;

/** What was looked up on a restaurant's own site; a part not found is null. */
export interface Researched {
  website: Looked<string> | null;
  phone: Looked<string> | null;
  /** "$" to "$$$$", from a menu and not from what commenters say. */
  price_tier: Looked<string> | null;
  hours: Looked<Week> | null;
  dishes: Looked<string[]> | null;
}

export interface RestaurantDetail {
  entity_key: string;
  summary: RestaurantSummary;
  // An AI-written paragraph; null for the many places without one.
  place_summary?: PlaceSummary | null;
  // Null for a place nobody looked up; absent from an older API.
  researched?: Researched | null;
  aspects: AspectDetail[];
  top_dishes: FacetValue[];
  top_descriptors: FacetValue[];
  neighborhoods: FacetValue[];
  addresses: unknown[] | null;
  // Every known location, the pinned one first; empty when none is known.
  locations?: Location[];
}

/** One thing two places are both described by: the word said of the open one
 *  and the word said of the match, often the same. */
export interface SimilarReason {
  here: string;
  there: string;
}

/** A place people describe the way they describe the open one. */
export interface SimilarPlace {
  entity_key: string;
  name: string;
  cuisine: string | null;
  /** Its neighborhood, or the wider area when that is all there is. */
  area: string | null;
  location: Location | null;
  pct: number | null;
  reasons: SimilarReason[];
}

/** The comments behind one match, said of the open place and of the match. */
export type SimilarSaid = Record<keyof SimilarReason, Mention[]>;

/** What a comment answers. Nothing else of it is given once it is `gone`:
 *  deleted from Reddit since. */
export interface ReplyTo {
  kind: "post" | "comment";
  gone: boolean;
  author?: string | null;
  created_utc?: string | null;
  /** A post's. */
  title?: string | null;
  /** Null for a post that is only its title. */
  body?: string | null;
}

export interface Mention {
  mention_id: number;
  comment_id: string;
  author: string | null;
  score: number | null;
  created_utc: string | null;
  body: string | null;
  // Relative ("/r/FoodNYC/...") or absolute; null when deleted from Reddit.
  permalink: string | null;
  was_deleted_later: boolean;
  thread_title: string | null;
  /** Null when it was never stored; absent from what Ask cites. */
  reply_to?: ReplyTo | null;
  is_negated: boolean;
  is_firsthand: boolean | null;
  aspects: Partial<Aspects> | null;
  /** What it says of the place overall, by the rating's own tests: null when
   *  it states no opinion. Absent from a search's evidence. */
  said?: "positive" | "negative" | "neutral" | "recommendation" | null;
  // Only from /voices: what this mention counted as, and the level it carried.
  voice?: string | null;
  level?: number | null;
  /** The name as the commenter typed it. */
  restaurant_raw?: string;
  /** Only when asked for (the dev view): this row as the extractor filled
   *  it, null for a row an older prompt wrote. */
  extraction?: ExtractionFields | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

/** A restaurant a stream comment mentions: what it is, where, and its percent
 *  positive, as the map's pins carry them. Absent from an older API. */
export interface FeedPlace {
  key: string;
  name: string;
  cuisine?: string | null;
  neighborhood?: string | null;
  pct?: number | null;
  location?: Location | null;
}

/** One post or comment in the live stream, newest first. `cursor` is opaque:
 *  pass it back as before= for older items or after= for newer ones. */
export interface FeedItem {
  kind: "post" | "comment";
  id: string;
  cursor: string;
  author: string | null;
  score: number | null;
  created_utc: string;
  body: string;
  permalink: string | null;
  was_deleted_later: boolean;
  /** The post's own title for a post; the thread it is in for a comment. */
  title: string | null;
  /** Posts only. */
  num_comments: number | null;
  /** Comments only: posts are not extracted. */
  places: FeedPlace[];
}

export interface Feed {
  items: FeedItem[];
}

/** The rating's categories; "taste" is the food, so it is not an AspectKey. */
export type RatingCategory = "taste" | "value" | "service" | "atmosphere" | "wait";
export type Badge = "consensus" | "overhyped_mixed" | "hidden_gem";
/** Each board ranks by one value and filters on the rest: no composite score. */
export type BoardId = OverallBoard | RatingCategory;
/** The comments to list behind a count (/voices). */
/** With a category, a voice list has no bare endorsements, recommenders or superlatives. */
export type CategoryVoice = "pos" | "neg" | "neutral" | "opinions" | "all";
export type OverallBoard = "top" | "popular" | "gems";
export type Voice = "pos" | "neg" | "neutral" | "endorse" | "recommenders" | "superlative" | "opinions" | "all";

export interface CategoryRating {
  pos: number;
  neg: number;
  neutral: number;
  // A fraction in [0, 1]; null when nobody was positive or negative.
  pct_pos: number | null;
  lb: number | null;
  rankable: boolean;
}

/** People, one voice each (their latest in the window, which is all time
 *  while window_days is 0). pos, neg and neutral
 *  are stated opinions; endorse is a bare recommendation. */
export interface Rating {
  window_days: number;
  pos: number;
  neg: number;
  neutral: number;
  endorse: number;
  superlative: number;
  recommenders: number;
  pct_pos: number | null;
  lb: number | null;
  neg_share: number | null;
  rankable: boolean;
  busy: boolean;
  badge: Badge | null;
  last_voice: string | null;
  categories: Partial<Record<RatingCategory, CategoryRating>>;
}

/** The settings and cut-offs the badges were made with. */
export interface RatingLines {
  window_days: number;
  z: number;
  min_rated: number;
  min_category_rated: number;
  busy_pct: number;
  share_pct: number;
  gem_pct: number;
  busy_line: number | null;
  share_line: number | null;
  gem_line: number | null;
}

export interface BoardResponse {
  board: BoardId;
  // Only the window the counts and series cover, never what was ranked on.
  window_days: WindowDays;
  bucket_days: 1 | 7;
  cuisine: string | null;
  borough: string | null;
  /** As on LedgerResponse. */
  bbox: number[] | null;
  lines: RatingLines;
  total: number;
  limit: number;
  offset: number;
  items: LedgerItem[];
}

/** The extraction schema's fields on one mention row. Levels run -2..2; null means the model said nothing. */
export interface ExtractionFields {
  kind: string | null;
  named_in: string | null;
  location: string | null;
  experience: string | null;
  opinion: string | null;
  overall_level: number | null;
  taste_level: number | null;
  value_level: number | null;
  service_level: number | null;
  atmosphere_level: number | null;
  wait_level: number | null;
  avoid: boolean | null;
  dish_opinions: { dish: string; level: number | null; avoid: boolean | null }[] | null;
  notes: { about: string; text: string }[] | null;
  tags: string[] | null;
  price_level: number | null;
  timeframe: string | null;
  trend: string | null;
  status: string | null;
  is_chain: boolean | null;
}

/** One mention row of /api/extractions: the fields, and which place it was read as. */
export interface ExtractedMention extends ExtractionFields {
  mention_id: number;
  restaurant_raw: string;
  entity_key: string;
  resolved_key: string | null;
  resolved_name: string | null;
}

export interface ExtractionGroup {
  prompt_hash: string;
  label: string;
  mentions: ExtractedMention[];
}

/** What the extractor took from one comment or post. `state` is the item's latest v6 read, null if never
 *  queued; `this_prompt` is false when that read was under another prompt than the one whose rows are shown,
 *  and `pending` is true while the item sits in a batch whose answer is not stored yet. */
export interface Extraction {
  item_id: string;
  groups: ExtractionGroup[];
  state: { extracted_at: string | null; failed: boolean; this_prompt: boolean; pending: boolean } | null;
}

/** What search matches in the browser: `[label, n]` rows, most used first.
 *  `n` is places for a cuisine or an area and mentions for a dish or a tag. */
export type TermRow = [string, number];
export interface SearchVocabulary {
  cuisines: TermRow[];
  areas: TermRow[];
  dishes: TermRow[];
  tags: TermRow[];
}

export interface SearchFilter {
  type: "cuisine" | "area" | "restaurant";
  value: string;
}

/** How the query was read, shown so a reader can see why a place is there. */
export interface SearchParse {
  search_text: string;
  include: SearchFilter[];
  exclude: SearchFilter[];
  ignored: string[];
  no_data: string[];
  hard: boolean;
}

export interface SearchItem {
  entity_key: string;
  name: string;
  cuisine: string | null;
  borough: string | null;
  neighborhood: string | null;
  /** The number the place is ranked by; `comments` are among the ones it counts. */
  people: number;
  total_people: number | null;
  best_similarity: number | null;
  /** How many comments `people` counts. Null when the count is the board's
   *  own, which the place's page opens. */
  comment_count?: number | null;
  /** The comments `people` counts, one mention each, in the order shown;
   *  `comments` are the first of them and api.searchComments reads the rest.
   *  A text match names only the first of them: past these, the rest are
   *  read by position (api.searchMatched). Null with the board's own count. */
  mention_ids: number[] | null;
  comments: Mention[];
  /** One line on the place, given with the board's own count, whose
   *  comments are not about what was searched for. */
  brief?: string | null;
  /** Where the map pins it; null when its coordinates are not known. */
  location: Location | null;
}

export interface SearchMatched {
  words: string[];
  need: number;
}

export interface SearchResponse {
  query: string;
  mode: "fast" | "full";
  /** A fast answer the vocabulary could not fully explain: ask again in full. */
  needs_model: boolean;
  source: "vocabulary" | "model" | "cache" | "unparsed" | "fallback";
  parse: SearchParse;
  /** ok: the text was matched by meaning. text: it could not be, so its
   *  words were matched as text. unavailable: it could not be and its words
   *  were not matched either, so the list is the board. none: no text. */
  semantic: "ok" | "text" | "none" | "unavailable";
  /** With semantic text: the words looked for, and how many of them a
   *  counted comment uses. */
  matched?: SearchMatched | null;
  ranked_by: "matching_people" | "people";
  total: number;
  items: SearchItem[];
  notes: string[];
}

// ---- A signed-in reader's own places (/api/me) ----

/** Who the page is talking to. `sign_in` is whether the site has sign-in at
 *  all; `email` is null for a reader who has not signed in. */
export interface Me {
  sign_in: boolean;
  email: string | null;
  /** The address of their Google account's picture, where there is one. */
  picture: string | null;
}

export type MyStatus = "been" | "want";
export type RatedKey = "overall" | RatingCategory;
/** -2 (bad) to 2 (great), the extraction's levels; null is "did not say". */
export type MyRatings = Record<RatedKey, number | null>;

/** A place as its keeper wants it kept; it replaces what was there. */
export interface MyPlaceIn {
  status: MyStatus;
  /** YYYY-MM-DD. Only with "been". */
  visited_on: string | null;
  ratings: MyRatings;
  /** A few words about the visit, for the reader alone. Only with "been". */
  note: string | null;
}

export interface MyPlace extends MyPlaceIn {
  entity_key: string;
  name: string;
  cuisine: string | null;
  location: { lat: number; lng: number } | null;
  /** The subreddit's percent positive, where it has one. */
  pct: number | null;
  /** False for a kept place the board no longer holds: listed, not openable. */
  on_board: boolean;
  /** When it was first kept, on either list. */
  created_at: string;
  updated_at: string;
}

/** A restaurant in a collection. `on_board` is as in MyPlace. */
export interface CollectionPlace {
  entity_key: string;
  name: string;
  cuisine: string | null;
  neighborhood: string | null;
  location: { lat: number; lng: number } | null;
  pct: number | null;
  on_board: boolean;
  /** The owner's word on why it is there, for whoever has the link. */
  note: string;
}

/** What a collection is, as its owner sends it. */
export interface CollectionIn {
  name: string;
  about: string;
  places: { entity_key: string; note: string }[];
}

/** Restaurants somebody put together. Its id is its link. */
export interface Collection {
  id: string;
  subreddit: string;
  name: string;
  about: string;
  places: CollectionPlace[];
  /** Whether it is the reader's, and whether they saved somebody else's. */
  own: boolean;
  saved: boolean;
  created_at: string;
}

/** What the account page shows beyond the address. */
export interface Account {
  /** When the reader first kept a place; null while they keep nothing. */
  since: string | null;
}

// ---- Ask (POST /api/ask) ----
// The shapes are the shared Ask contract's, field for field; the server's
// loop builds them (app/routers/ask.py).

export interface AskMessage {
  role: "user" | "assistant";
  content: string;
}

/** The whole conversation, resent each time: the server keeps nothing
 *  between requests, and the last message is the reader's. */
export interface AskRequest {
  messages: AskMessage[];
}

/** A comment the answer cites as [c:<id>]. permalink is null when the
 *  comment was later deleted from Reddit, and then nothing links to it.
 *  When the server could not look the cited comments up (a database
 *  outage at the end of an answer) it keeps the citation with every field
 *  but id null, so each of them may be. */
export interface AskCitation {
  id: string;
  author: string | null;
  body: string | null;
  score: number | null;
  /** ISO 8601. */
  created_utc: string | null;
  permalink: string | null;
  thread_id: string | null;
  thread_title: string | null;
  entity_key: string | null;
  name: string | null;
}

/** A place the answer names as [p:<entity_key>]. */
export interface AskPlace {
  entity_key: string;
  name: string;
  cuisine: string | null;
  borough: string | null;
  /** [lat, lng] where the map pins it; null when it is not known. */
  location: [number, number] | null;
}

/** GET /api/ask/status: whether the server will answer at all. */
export interface AskStatus {
  enabled: boolean;
}

/** One tool call the model made on the way to the answer. */
/** A lookup and what it was asked for: find, place, comments or sql. */
export interface AskLookup {
  tool: string;
  args: Record<string, unknown>;
}

export interface AskStep extends AskLookup {
  ms: number;
  summary: string;
  error: boolean;
}

export interface AskUsage {
  rounds: number;
  input_tokens: number;
  output_tokens: number;
  usd: number;
}

/** How a question ended. "search_unavailable" is not an answer: search
 *  could not run, and `answer` only says to try again (lib/ask.ts turnFor
 *  shows it as a failure). Absent from a server older than the field. */
export type AskOutcome = "answered" | "cut_off" | "incomplete" | "refused" | "search_unavailable";

/** What a question being answered says on the way (POST /api/ask?stream=true,
 *  one per `data:` line; lib/ask.ts asEvent checks the shape). `round`: a
 *  model call began, and any text shown so far was not the answer. `text`:
 *  that call's next words, not yet checked. `tools`: lookups began, which the
 *  server makes some of itself before the first round and a call asks for
 *  instead of answering. `steps`: they came back. The stream ends with the
 *  answer itself or a failure, which api.askStream returns or throws. */
export type AskEvent =
  | { type: "round"; n: number }
  | { type: "text"; text: string }
  | { type: "tools"; calls: AskLookup[] }
  | { type: "steps"; steps: AskStep[] };

export interface AskResponse {
  /** Plain text in the small markup lib/askMarkup.ts reads. */
  answer: string;
  outcome?: AskOutcome;
  citations: Record<string, AskCitation>;
  places: Record<string, AskPlace>;
  steps: AskStep[];
  usage: AskUsage;
  /** Sentences for the reader, shown as they are. */
  notes: string[];
  /** The request's whole flow, only when asked for (?dev=1; app/ask/flow.py).
   *  Read it through lib/askFlow.ts asTrace, which checks its shape. */
  trace?: unknown;
  /** Said instead of a trace when the server could not build one. */
  trace_error?: string;
}

// ---- The flow of one Ask (POST /api/ask?trace=true, app/ask/flow.py) ----
// Every time is in milliseconds; `at` is from the start of the request.

export interface AskTokens {
  /** Input read at the full rate. */
  input: number;
  cache_read: number;
  cache_write: number;
  output: number;
  /** The part of the output spent thinking, when the API says; else null. */
  thinking: number | null;
}

/** How a tool call ended. search_unavailable: search could not embed its
 *  queries, which ended the question; stopped: given up on because of it. */
export type AskCallStatus = "ok" | "error" | "unavailable" | "timed_out" | "not_started" | "search_unavailable" | "stopped";

/** One model call. */
export interface AskTraceTurn {
  at: number;
  ms: number;
  stop: string | null;
  tokens: AskTokens;
  usd: number;
  /** Sent without tools, to make the model answer now. */
  final: boolean;
  /** Why: "rounds", "spend", "time" or "empty". */
  final_reason: string | null;
  effort: string | null;
  thinking_blocks: number;
  tool_calls: number;
  /** What the model wrote in words this turn: a preamble, or the answer. */
  text: string;
  text_chars: number;
  /** Set when another model than the request's answered (a fallback). */
  answered_by?: string;
}

/** One tool call. */
export interface AskTraceCall {
  id: string;
  tool: string;
  /** Exactly as the model sent them: usually an object, but any JSON value. */
  args: unknown;
  at: number;
  ms: number;
  status: AskCallStatus;
  summary: string | null;
  /** The size of what the model was sent, in characters. */
  chars: number | null;
  /** What the model was told, for any status but ok. */
  message?: string;
  /** The model saw only the first 32,000 characters. */
  cut_for_model?: boolean;
  /** Dollars spent outside the model (embedding). */
  usd?: number;
  /** The tool's reply, plain text from every tool but sql, shortened to the
   *  trace's cap when it was larger. */
  reply?: unknown;
  reply_size?: number;
  /** What was shortened, as lines. */
  reply_cut?: string[];
}

export interface AskTraceWave {
  /** From 1; 0 is the first look, made before the model was asked anything. */
  n: number;
  /** Null for the first look alone. */
  model: AskTraceTurn | null;
  calls: AskTraceCall[];
}

export interface AskCiteRef {
  kind: "comment" | "place";
  id: string;
}

export interface AskTrace {
  version: number;
  totals: {
    ms: number;
    model_ms: number;
    /** Wall time with at least one tool running. */
    tool_ms: number;
    rounds: number;
    tool_calls: number;
    failed_calls: number;
    usd: number;
    model_usd: number;
    embedding_usd: number;
    tokens: AskTokens;
    model: string | null;
    /** Other models that answered a call (server-side fallback). */
    answered_by: string[];
    effort: string | null;
    thinking: string | null;
    outcome: string | null;
    stopped: string | null;
    daily_cap: string | null;
  };
  waves: AskTraceWave[];
  citations: {
    kept: AskCiteRef[];
    removed: (AskCiteRef & { why: "not_shown" | "not_found" | string })[];
    lookup_failed: boolean;
  };
  notes: string[];
  left_out: { tool: string; why: string }[];
  limits: {
    /** Where the loop cuts a reply to the model (app/ask/loop.py RESULT_CEILING). */
    result_ceiling: number | null;
    /** Where this trace cut each reply, and its whole size limit. */
    reply_cap: number | null;
    total_cap: number | null;
  };
  size: number;
}
