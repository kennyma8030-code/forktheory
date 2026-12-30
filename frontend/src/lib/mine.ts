// A signed-in reader's own places: been to, want to go, and what they made
// of each. Pure and free of runtime imports so the rules can be tested on
// their own (frontend/tests); state/mine.ts is the part that talks to the API.
import type { MyPlace, MyPlaceIn, MyRatings, MyStatus, RatedKey } from "../api/types";

/** The extraction's five levels, worst first: what a rating is one of. */
export const LEVELS: { level: number; label: string }[] = [
  { level: -2, label: "Awful" },
  { level: -1, label: "Poor" },
  { level: 0, label: "Fine" },
  { level: 1, label: "Good" },
  { level: 2, label: "Great" },
];

/** What a reader rates, in the order shown: the place as a whole, then the
 *  five things the subreddit's rating is split into (lib/rating.ts). */
export const RATED: { key: RatedKey; label: string }[] = [
  { key: "overall", label: "Overall" },
  { key: "taste", label: "Food" },
  { key: "value", label: "Value" },
  { key: "service", label: "Service" },
  { key: "atmosphere", label: "Atmosphere" },
  { key: "wait", label: "Wait" },
];

/** The lesser five, which a visit can be rated on besides. */
export const PARTS = RATED.slice(1);

/** The longest note the API keeps (app/mine.py MAX_NOTE). */
export const NOTE_MAX = 500;

export const NO_RATINGS: MyRatings = { overall: null, taste: null, value: null, service: null, atmosphere: null, wait: null };

export const levelLabel = (level: number | null | undefined): string | null =>
  LEVELS.find((l) => l.level === level)?.label ?? null;

/** How the city's list treats the reader's places: untouched, without the
 *  ones they have been to, or replaced by one of their own two lists. */
export type MineView = "" | "hide" | "been" | "want";
export const isMineView = (v: string | null): v is MineView => v === "" || v === "hide" || v === "been" || v === "want";
/** Whether the view is a list of the reader's own, shown where the ranking would be. */
export const isOwnList = (v: MineView): v is "been" | "want" => v === "been" || v === "want";

/** A day as the API takes it, in the reader's own calendar: a dinner at
 *  eleven at night is today, not the day UTC has moved on to. */
export function isoDay(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

const MONTHS = [
  "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December",
];

/** "Nov 2" from "2026-11-02", with the year only when it is not `thisYear`:
 *  a visit's date in a list, where the year is nearly always this one. */
export function dayShort(iso: string | null | undefined, thisYear: number): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso ?? "");
  const month = m && MONTHS[Number(m[2]) - 1]?.slice(0, 3);
  if (!m || !month) return null;
  return Number(m[1]) === thisYear ? `${month} ${Number(m[3])}` : `${month} ${Number(m[3])}, ${m[1]}`;
}

/** "December 2026" from a moment the API names, in the reader's own calendar:
 *  the month an account dates from. Null for anything that is not a moment. */
export function monthWords(moment: string | null | undefined): string | null {
  const d = moment ? new Date(moment) : null;
  return d && !Number.isNaN(d.getTime()) ? `${MONTHS[d.getMonth()]} ${d.getFullYear()}` : null;
}

/** A rating as a step of five, in a colour that says how good: red, orange,
 *  yellow, green and a stronger green (styles/tokens.css --dot-*). */
export interface Step {
  n: number;
  tone: "awful" | "poor" | "fine" | "good" | "great";
  /** The colour's hue in degrees, for the map's dots, which no stylesheet
   *  reaches (map/style.ts). */
  hue: number;
}

const STEPS: Step[] = [
  { n: 1, tone: "awful", hue: 3 }, { n: 2, tone: "poor", hue: 26 }, { n: 3, tone: "fine", hue: 47 }, { n: 4, tone: "good", hue: 100 }, { n: 5, tone: "great", hue: 142 },
];
export const TONES = STEPS.map((s) => s.tone);
export const HUES = STEPS.map((s) => s.hue);

/** The reader's own level, Awful to Great, as one of the five steps. */
export const levelStep = (level: number | null | undefined): Step | null =>
  (level != null && STEPS[level + 2]) || null;

/** What to send to keep a place as `status`, starting from how it is kept
 *  now. Marking a place as been to for the first time dates the visit today;
 *  moving it to "want to go" drops the visit, the rating and the note, as the
 *  API does. */
export function withStatus(kept: MyPlace | null, status: MyStatus, today: string): MyPlaceIn {
  if (status === "want") return { status, visited_on: null, ratings: NO_RATINGS, note: null };
  if (kept?.status === "been") return { status, visited_on: kept.visited_on, ratings: kept.ratings, note: kept.note };
  return { status, visited_on: today, ratings: NO_RATINGS, note: null };
}

/** A place as it is kept now, as it would be sent: what puts it back after
 *  a change, or carries the rest of it along with one. */
export const asKept = (p: MyPlace): MyPlaceIn => ({ status: p.status, visited_on: p.visited_on, ratings: p.ratings, note: p.note });

/** A visit as the rating dialog hands it over: the day, and what the reader
 *  made of it. A note of nothing but spaces is no note. */
export function withVisit(ratings: MyRatings, note: string, day: string | null): MyPlaceIn {
  return { status: "been", visited_on: day, ratings, note: note.trim().slice(0, NOTE_MAX) || null };
}

/** Whether a visit says more than how the place was as a whole. */
export const saysMore = (p: Pick<MyPlaceIn, "ratings" | "note">): boolean => !!p.note || PARTS.some(({ key }) => p.ratings[key] != null);

/** The list after a place is kept as `body`, before the API has answered:
 *  the changed place first, as the API orders them. */
export function keptAs(places: MyPlace[], key: string, body: MyPlaceIn, base: PlaceBase): MyPlace[] {
  const was = places.find((p) => p.entity_key === key);
  const now: MyPlace = {
    ...base, ...was, entity_key: key, on_board: true,
    status: body.status, visited_on: body.visited_on, ratings: body.ratings, note: body.note,
    created_at: was?.created_at ?? new Date().toISOString(), updated_at: new Date().toISOString(),
  };
  return [now, ...places.filter((p) => p.entity_key !== key)];
}

/** The keys a list leaves out: the places the reader has been to, while
 *  they have asked not to see those. */
export function hiddenKeys(view: MineView, places: MyPlace[]): Set<string> {
  return new Set(view === "hide" ? places.filter((p) => p.status === "been").map((p) => p.entity_key) : []);
}

/** What is known of a place before the API has answered with its own row. */
export type PlaceBase = Pick<MyPlace, "name" | "cuisine" | "location" | "pct">;

/** A change on its way to the API: the place kept as `body`, or let go of
 *  where that is null. */
export interface Change {
  key: string;
  body: MyPlaceIn | null;
  base: PlaceBase | null;
}

/** The reader's places with what they have just changed laid over what the
 *  API last said. Drawn from both each time, so that a change the API
 *  refuses is undone by leaving it out, and the others stand. */
export const withChanges = (held: MyPlace[], changes: Iterable<Change>): MyPlace[] =>
  [...changes].reduce(
    (places, { key, body, base }) => (body && base ? keptAs(places, key, body, base) : places.filter((p) => p.entity_key !== key)),
    held,
  );

/** What the profile's lists can be put in order of. */
export type KeptOrder = "name" | "city" | "cuisine" | "pct" | "level" | "day";

/** The day a list shows for a place: the visit's, or when it was wished for. */
export const keptDay = (p: MyPlace): string | null => (p.status === "been" ? p.visited_on : isoDay(new Date(p.created_at)));

/** The profile's rows in the order asked for. One with nothing to go by is
 *  last whichever way round the list is, and a tie is the newest first. */
export function inOrder<T extends MyPlace & { city: { name: string } }>(rows: readonly T[], by: KeptOrder, down: boolean): T[] {
  const of = (p: T): string | number | null =>
    by === "name" ? p.name : by === "city" ? p.city.name : by === "cuisine" ? p.cuisine : by === "pct" ? p.pct : by === "level" ? p.ratings.overall : keptDay(p);
  return [...rows].sort((a, b) => {
    const x = of(a), y = of(b);
    if (x === null || y === null) return x === y ? b.created_at.localeCompare(a.created_at) : x === null ? 1 : -1;
    const way = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
    return (down ? -way : way) || b.created_at.localeCompare(a.created_at);
  });
}
