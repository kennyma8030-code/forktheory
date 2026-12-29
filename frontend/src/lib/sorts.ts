// The rankings of the city view: what each asks the API for, what it is
// called, and which score a row shows for it. Pure, so it can be tested on
// its own (frontend/tests).
import type { BoardId, LedgerItem, RatedKey, WindowDays } from "../api/types";
import type { IconName } from "./icons";
import type { SortId } from "../state/route";
import { isRankable, pct } from "./rating.ts";

export interface SortDef {
  id: SortId;
  label: string;
  /** What it says of one place, on the landing page's cards. */
  full: string;
  icon: IconName;
  /** The rating board it reads; the ledger answers talked. */
  board: BoardId | null;
  /** The period its counts cover unless the reader picks another. */
  window: WindowDays;
  /** The rated thing it ranks by, whose score its rows show. */
  of: RatedKey;
}

// "Highest rated" is the rating's Top board: every place with a stated
// opinion, ranked by how sure we are it is liked. Its id stays `loved`, the
// name it had as "Most loved", because the id is the `sort` in shared URLs.
// The window of a board only sets the mention counts shown in a
// restaurant's numbers, never the ranking.
export const SORTS: SortDef[] = [
  { id: "talked", label: "Most talked about", full: "Most talked about", icon: "talk", board: null, window: 365, of: "overall" },
  { id: "loved", label: "Highest rated", full: "Highest rated", icon: "star", board: "top", window: 365, of: "overall" },
  { id: "popular", label: "Most recommended", full: "Most recommended", icon: "thumb", board: "popular", window: 365, of: "overall" },
  { id: "gems", label: "Hidden gems", full: "Hidden gem", icon: "gem", board: "gems", window: 365, of: "overall" },
  { id: "taste", label: "Best food", full: "Best food", icon: "fork", board: "taste", window: 365, of: "taste" },
  { id: "value", label: "Best value", full: "Best value", icon: "wallet", board: "value", window: 365, of: "value" },
  { id: "service", label: "Best service", full: "Best service", icon: "heart", board: "service", window: 365, of: "service" },
  { id: "atmosphere", label: "Best atmosphere", full: "Best atmosphere", icon: "sunrise", board: "atmosphere", window: 365, of: "atmosphere" },
  { id: "wait", label: "Shortest wait", full: "Shortest wait", icon: "clock", board: "wait", window: 365, of: "wait" },
];
/** Where the rankings of the place as a whole end and those of one thing begin. */
export const WHOLE_SORTS = 4;

export const sortOf = (id: SortId): SortDef => SORTS.find((s) => s.id === id) ?? SORTS[0];

/** The whole percent of `item`'s voices that are positive about the place,
 *  or about one thing of it. Null with too few of them to say: "100%" of
 *  three people is not a rating, here or on the restaurant's own page. */
export function shareOf(item: Pick<LedgerItem, "rating">, of: RatedKey = "overall"): number | null {
  const r = item.rating;
  if (!r) return null;
  if (of === "overall") return isRankable(r) && r.pct_pos != null ? pct(r.pct_pos) : null;
  const c = r.categories[of];
  return c && c.rankable && c.pct_pos != null ? pct(c.pct_pos) : null;
}
