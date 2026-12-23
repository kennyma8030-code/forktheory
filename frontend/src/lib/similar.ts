// What a similar place's card says of why it is there. Pure, so it is tested
// on its own (frontend/tests/similar.test.ts).
import type { SimilarReason } from "../api/types";

/** The words the two places share, as a line: "Pastrami, Jewish deli". Where
 *  the two are described by different words for one thing it is the match's
 *  own, since the card is about the match. */
export function sharedWords(reasons: SimilarReason[]): string {
  const said = [...new Set(reasons.map((r) => r.there))].join(", ");
  return said.charAt(0).toUpperCase() + said.slice(1);
}

/** What to mark in the comments of either side. */
export const wordsOf = (reasons: SimilarReason[], side: keyof SimilarReason): string[] => [...new Set(reasons.map((r) => r[side]))];
