import { priceWord } from "../../lib/details";

/** A price tier as its dollar signs, and said in a word to a screen reader.
 *  Nothing for a place with no price. */
export function Price({ tier }: { tier: string | null | undefined }) {
  const word = tier ? priceWord(tier) : null;
  if (!tier || !word) return null;
  return (
    <span className="price" role="img" aria-label={word}>{tier}</span>
  );
}
