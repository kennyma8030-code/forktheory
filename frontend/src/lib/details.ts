// A restaurant's own details as its page says them (place/Details.tsx): its
// hours as a week, its links, its price in a word. Pure and free of runtime
// imports, so it can be tested on its own (frontend/tests).
import type { Looked, Researched, Week, Weekday } from "../api/types";

export const WEEKDAYS: { key: Weekday; label: string }[] = [
  { key: "mon", label: "Monday" }, { key: "tue", label: "Tuesday" }, { key: "wed", label: "Wednesday" }, { key: "thu", label: "Thursday" },
  { key: "fri", label: "Friday" }, { key: "sat", label: "Saturday" }, { key: "sun", label: "Sunday" },
];

const ZONES: Record<string, string> = {
  FoodNYC: "America/New_York",
  FoodLosAngeles: "America/Los_Angeles",
  FoodSanDiego: "America/Los_Angeles",
  austinfood: "America/Chicago",
  chicagofood: "America/Chicago",
  denverfood: "America/Denver",
  FoodToronto: "America/Toronto",
};

/** What day it is in the city, which is not always the reader's: a Friday
 *  evening in Los Angeles is Saturday in London. A city with no zone here
 *  gets the reader's own day. */
export const todayIn = (subreddit: string, now = new Date()): Weekday =>
  new Intl.DateTimeFormat("en-US", { weekday: "short", timeZone: ZONES[subreddit] }).format(now).toLowerCase() as Weekday;

/** "16:30" as "4:30 PM", and "24:00" as the midnight it is. */
function clock(at: string): string {
  const [h, m] = at.split(":").map(Number);
  return `${h % 12 || 12}${m ? `:${String(m).padStart(2, "0")}` : ""} ${h % 24 < 12 ? "AM" : "PM"}`;
}

/** One day's hours, a line for each stretch it is open. */
export function dayLines(ranges: string[]): string[] {
  if (!ranges.length) return ["Closed"];
  return ranges.map((r) => {
    if (r === "00:00-24:00") return "Open 24 hours";
    const [from, to] = r.split("-");
    return `${clock(from)} to ${clock(to)}`;
  });
}

/** Whether every day has the same hours, so that one line says the week. */
export const sameAllWeek = (week: Week): boolean => WEEKDAYS.every(({ key }) => week[key].join() === week.mon.join());

/** A link from someone else's page, or null when it is not one to give a
 *  reader: only http and https, and no user name, since
 *  https://known.com@other.com opens other.com. */
export function webLink(text: string): { href: string; host: string } | null {
  try {
    const url = new URL(text);
    if (!/^https?:$/.test(url.protocol) || url.username || url.password) return null;
    return { href: url.href, host: url.hostname.replace(/^www\./, "") };
  } catch {
    return null;
  }
}

const PRICES = ["Inexpensive", "Moderate", "Expensive", "Very expensive"];

/** "$$" in a word. Not in dollars: a set menu's tier is not a main's price. */
export const priceWord = (tier: string): string | null => (/^\${1,4}$/.test(tier) ? PRICES[tier.length - 1] : null);

export interface Checked {
  /** "Dec 23, 2026" */
  day: string;
  /** What was read that day, and the page each was read on. */
  of: { what: string; href: string; host: string }[];
}

const SOURCED: [keyof Researched, string][] = [["hours", "hours"], ["phone", "phone"], ["price_tier", "price"], ["dishes", "menu"]];

/** Where the details were read and when, a line for each day they were read
 *  on. The website is left out: it is its own source. So are the dishes,
 *  unless the page lists them (`menu`). */
export function sources(r: Researched, menu: boolean): Checked[] {
  const days = new Map<string, Checked["of"]>();
  for (const [field, what] of SOURCED) {
    const found: Looked<unknown> | null = field === "dishes" && !menu ? null : r[field];
    const at = found && webLink(found.source_url);
    if (!at) continue;
    const day = new Date(found.checked_at).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
    days.set(day, [...(days.get(day) ?? []), { what, ...at }]);
  }
  return [...days].map(([day, of]) => ({ day, of }));
}

/** Whether an address is the only one the page shows for the place, by its
 *  number: a licence and a website spell the rest of a street differently. */
export const sameDoor = (a: string, b: string): boolean => {
  const number = (s: string) => /^\s*(\d[\w-]*)/.exec(s)?.[1].toLowerCase();
  return number(a) !== undefined && number(a) === number(b);
};
