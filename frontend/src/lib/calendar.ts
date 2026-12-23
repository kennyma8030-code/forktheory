// The days of the date picker (profile/DayPicker.tsx), as the API writes them:
// "2026-11-02", and "2026-11" for a month. Worked out in the reader's own
// calendar and never through a time zone. Pure, so it can be tested on its own
// (frontend/tests).
import { isoDay } from "./mine.ts";

const parts = (iso: string) => iso.split("-").map(Number);

export const monthOf = (day: string): string => day.slice(0, 7);

/** The day so many days after `day`, or before it. */
export function dayAfter(day: string, by: number): string {
  const [y, m, d] = parts(day);
  return isoDay(new Date(y, m - 1, d + by));
}

export function monthAfter(month: string, by: number): string {
  const [y, m] = parts(month);
  return monthOf(isoDay(new Date(y, m - 1 + by, 1)));
}

/** The same day of another month, or that month's last where it is shorter. */
export function sameDay(day: string, by: number): string {
  const days = monthDays(monthAfter(monthOf(day), by)).filter((d) => d !== null);
  return days[Math.min(days.length, Number(day.slice(8))) - 1];
}

/** A month as a calendar's cells: nothing for the days of its first week,
 *  Sunday first, that belong to the month before. */
export function monthDays(month: string): (string | null)[] {
  const [y, m] = parts(month);
  const before = new Date(y, m - 1, 1).getDay(), days = new Date(y, m, 0).getDate();
  return [...Array.from({ length: before }, () => null), ...Array.from({ length: days }, (_, i) => `${month}-${String(i + 1).padStart(2, "0")}`)];
}
