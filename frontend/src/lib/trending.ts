// What the Trending page works out from the ledger's rising list and the
// feed: how a rise is put, the bars beside it, how long ago something was
// said, and the pins. Pure, so it can be tested on its own (frontend/tests).
import type { FeedItem, FeedPlace, LedgerItem } from "../api/types";
import { ago } from "./format.ts";
import { shareOf } from "./sorts.ts";

/** A place the Trending page names, for the map to pin. */
export interface TrendPin { key: string; name: string; lat: number; lng: number; pct: number | null; cuisine: string | null }

/** Fewer mentions than this before is no base for a percent: two becoming
 *  sixty-seven is not usefully "3,250%". */
const LEAST_BASE = 5;

/** How far a place has risen: a percent where there was enough talk before to
 *  take one of, and otherwise how many more mentions there are now. Most
 *  places that rise come from nothing, where a percent does not exist. */
export function riseOf({ current, previous }: Pick<LedgerItem, "current" | "previous">): string {
  const more = current - previous;
  return previous >= LEAST_BASE ? `${Math.round((more / previous) * 100).toLocaleString()}%` : `+${more.toLocaleString()}`;
}

/** The two numbers behind it, for its tip. */
export const riseTip = ({ current, previous }: Pick<LedgerItem, "current" | "previous">, days: number): string =>
  `${current.toLocaleString()} mentions in ${days} days, ${previous ? previous.toLocaleString() : "none"} in the ${days} before`;

export interface Bar {
  /** Its height, as a whole percent of the tallest. */
  h: number;
  /** In the period the rise is measured over, not the one before it. */
  now: boolean;
}

/** A place's mentions as a few bars, oldest first: the period before, then
 *  this one, each cut into `each` equal parts. Days one by one would be sixty
 *  slivers. An empty one keeps a stub, so the row still reads as a chart. */
export function barsOf(item: Pick<LedgerItem, "series" | "previous_series">, each = 6): Bar[] {
  const cut = (days: number[], now: boolean) => Array.from({ length: each }, (_, i) => {
    const part = days.slice(Math.round((i * days.length) / each), Math.round(((i + 1) * days.length) / each));
    return { n: part.reduce((a, b) => a + b, 0), now };
  });
  const all = [...cut(item.previous_series, false), ...cut(item.series, true)];
  const top = Math.max(1, ...all.map((b) => b.n));
  return all.map((b) => ({ h: Math.max(6, Math.round((b.n / top) * 100)), now: b.now }));
}

const MINUTE = 6e4, HOUR = 60 * MINUTE, DAY = 24 * HOUR;

/** How long ago, in words: "5 days ago". Past a month, the date. The page
 *  calls these the newest, so it has to say how old the newest is. */
export function agoWords(iso: string, now = Date.now()): string {
  const gone = now - Date.parse(iso);
  if (!(gone >= MINUTE)) return ago(iso, now);
  if (gone >= 30 * DAY) return ago(iso, now);
  const [n, unit] = gone < HOUR ? [gone / MINUTE, "minute"] : gone < DAY ? [gone / HOUR, "hour"] : [gone / DAY, "day"];
  const whole = Math.floor(n as number);
  return `${whole} ${unit}${whole === 1 ? "" : "s"} ago`;
}

/** `items` with the next page under them. The pages are read by cursor, so
 *  they do not overlap, but a page asked for twice would put a comment on the
 *  list twice. */
export function withOlder(items: FeedItem[], page: FeedItem[]): FeedItem[] {
  const have = new Set(items.map((i) => i.id));
  return [...items, ...page.filter((i) => !have.has(i.id))];
}

export const risingPins = (items: LedgerItem[]): TrendPin[] => items.flatMap((i) => (i.location
  ? [{ key: i.entity_key, name: i.name, lat: i.location.lat, lng: i.location.lng, pct: shareOf(i), cuisine: i.cuisine }]
  : []));

/** Every place the comments name, once each, the latest named first. */
export function saidPins(items: FeedItem[]): TrendPin[] {
  const places = new Map<string, FeedPlace>();
  for (const i of items) for (const p of i.places) if (!places.has(p.key)) places.set(p.key, p);
  return [...places.values()].flatMap((p) => (p.location
    ? [{ key: p.key, name: p.name, lat: p.location.lat, lng: p.location.lng, pct: p.pct ?? null, cuisine: p.cuisine ?? null }]
    : []));
}
