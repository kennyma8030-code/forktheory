// How a rating is put into words. Pure and free of runtime imports so the
// wording can be tested on its own (frontend/tests).
import type { Rating } from "../api/types";

/** A fraction as a whole percent: 0.836 -> 84. */
export const pct = (f: number) => Math.round(f * 100);

/** People who stated an opinion, for or against. Neutral and bare
 *  recommendations are not in it: they are not a vote either way. */
export const people = (r: { pos: number; neg: number }) => r.pos + r.neg;

/** Whether the rating can say anything. A null rating or one under the
 *  minimum number of people has no score to show. */
export const isRankable = (r: Rating | null | undefined): boolean => !!r && r.rankable && r.pct_pos != null;

/** A whole percent as a score out of ten: 74 reads 7.4, and 100
 *  reads 10.0, so a round score lines up with the rest. */
export const outOfTen = (percent: number): string => (percent / 10).toFixed(1);

/** The colour of a percentage, as an inline style: `--q` is the whole
 *  percent, and `.q` (styles/global.css) turns it into a hue from red at 0
 *  to green at 100, so every percent has a colour of its own. */
export const quality = (percent: number) => ({ "--q": Math.max(0, Math.min(100, Math.round(percent))) }) as Record<string, number>;
