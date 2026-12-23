// What a similar place's card says of why it is there. Pure, so it is tested
// on its own (frontend/tests/similar.test.ts).
import type { SimilarPlace, SimilarReason } from "../api/types";

/** The words the two places share, as a line: "Pastrami, Jewish deli". Where
 *  the two are described by different words for one thing it is the match's
 *  own, since the card is about the match. */
export function sharedWords(reasons: SimilarReason[]): string {
  const said = [...new Set(reasons.map((r) => r.there))].join(", ");
  return said.charAt(0).toUpperCase() + said.slice(1);
}

/** What the button under a card is called. The words alone do not say that it
 *  unfolds comments, nor whose. They come first, as they do on the screen. */
export const whyLabel = (p: Pick<SimilarPlace, "name" | "reasons">): string => `${sharedWords(p.reasons)}: show the comments, ${p.name}`;

/** What to mark in the comments of either side. */
export const wordsOf = (reasons: SimilarReason[], side: keyof SimilarReason): string[] => [...new Set(reasons.map((r) => r[side]))];
