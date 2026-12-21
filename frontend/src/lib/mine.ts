// A signed-in reader's own places: been to, want to go, and what they made
// of each. Pure and free of runtime imports so the rules can be tested on
// their own (frontend/tests); state/mine.ts is the part that talks to the API.
import type { MyPlace, MyPlaceIn, MyRatings, MyStatus, RatedKey } from "../api/types";

/** The extraction's five levels, worst first: what a rating is one of. */
export const LEVELS: { level: number; label: string }[] = [
  { level: -2, label: "Bad" },
  { level: -1, label: "Poor" },
  { level: 0, label: "Fine" },
  { level: 1, label: "Good" },
  { level: 2, label: "Great" },
];

/** What a reader rates, in the order shown: the place as a whole, then the
 *  five things the subreddit's rating is split into (lib/rating.ts). */
export const RATED: { key: RatedKey; label: string }[] = [
  { key: "overall", label: "Overall" },
  { key: "taste", label: "Taste" },
  { key: "value", label: "Value" },
  { key: "service", label: "Service" },
  { key: "atmosphere", label: "Atmosphere" },
  { key: "wait", label: "Wait" },
];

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

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2 Nov 2026" from "2026-11-02", read as the calendar day it names and
 *  never through a time zone. Null for anything else. */
export function dayWords(iso: string | null | undefined): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso ?? "");
  if (!m) return null;
  const month = MONTHS[Number(m[2]) - 1];
  return month ? `${Number(m[3])} ${month} ${m[1]}` : null;
}

/** "Nov 2" from "2026-11-02", with the year only when it is not `thisYear`:
 *  a visit's date in a list, where the year is nearly always this one. */
export function dayShort(iso: string | null | undefined, thisYear: number): string | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso ?? "");
  const month = m && MONTHS[Number(m[2]) - 1];
  if (!m || !month) return null;
  return Number(m[1]) === thisYear ? `${month} ${Number(m[3])}` : `${month} ${Number(m[3])}, ${m[1]}`;
}

/** "Dec 2026" from a moment the API names, in the reader's own calendar:
 *  the month an account dates from. Null for anything that is not a moment. */
export function monthWords(moment: string | null | undefined): string | null {
  const d = moment ? new Date(moment) : null;
  return d && !Number.isNaN(d.getTime()) ? `${MONTHS[d.getMonth()]} ${d.getFullYear()}` : null;
}

/** A rating as the profile's lists draw it: so many of five dots filled, in
 *  a colour that says how good. `low` has no colour of its own, on purpose:
 *  the profile keeps red and orange for nothing but the name. */
export interface Dots {
  n: number;
  tone: "great" | "good" | "fine" | "low";
}

const DOTS: Dots[] = [
  { n: 1, tone: "low" }, { n: 2, tone: "low" }, { n: 3, tone: "fine" }, { n: 4, tone: "good" }, { n: 5, tone: "great" },
];

/** The reader's own level, Bad to Great, as one to five dots. */
export const levelDots = (level: number | null | undefined): Dots | null =>
  (level != null && DOTS[level + 2]) || null;

/** The subreddit's percent positive as dots: five from 90, four from 75,
 *  three from 60, two from 45, one below. */
export function pctDots(percent: number | null | undefined): Dots | null {
  if (percent == null) return null;
  return DOTS[percent >= 90 ? 4 : percent >= 75 ? 3 : percent >= 60 ? 2 : percent >= 45 ? 1 : 0];
}

/** What to send to keep a place as `status`, starting from how it is kept
 *  now. Marking a place as been to for the first time dates the visit today;
 *  moving it to "want to go" drops the visit, the rating and the note, as the
 *  API does. */
export function withStatus(kept: MyPlace | null, status: MyStatus, today: string): MyPlaceIn {
  if (status === "want") return { status, visited_on: null, ratings: NO_RATINGS, note: null };
  if (kept?.status === "been") return { status, visited_on: kept.visited_on, ratings: kept.ratings, note: kept.note };
  return { status, visited_on: today, ratings: NO_RATINGS, note: null };
}

/** A visit as the rating dialog hands it over: been today, with what the
 *  reader made of it. A note of nothing but spaces is no note. */
export function withVisit(ratings: MyRatings, note: string, today: string): MyPlaceIn {
  return { status: "been", visited_on: today, ratings, note: note.trim().slice(0, NOTE_MAX) || null };
}

/** A rating changed on a place the reader has been to. Choosing the level a
 *  thing already has takes it off: there is no other way to un-rate. */
export function withRating(kept: MyPlace, key: RatedKey, level: number): MyPlaceIn {
  const ratings = { ...kept.ratings, [key]: kept.ratings[key] === level ? null : level };
  return { status: "been", visited_on: kept.visited_on, ratings, note: kept.note };
}

/** The list after a place is kept as `body`, before the API has answered:
 *  the changed place first, as the API orders them. */
export function keptAs(places: MyPlace[], key: string, body: MyPlaceIn, base: Pick<MyPlace, "name" | "cuisine" | "location" | "pct">): MyPlace[] {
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

/** The small line under a kept place's name in the reader's own lists. */
export function keptLine(p: MyPlace): string {
  if (p.status === "want") return "Want to go";
  const day = dayWords(p.visited_on);
  return day ? `Been ${day}` : "Been";
}
