// The few words that say why a search found a place. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import type { SearchResponse } from "../src/api/types";
import { excerpt, whyTerms } from "../src/lib/why.ts";

const text = (bodies: (string | null)[], terms: string[]) => excerpt(bodies, terms)?.map((p) => (p.hit ? `[${p.text}]` : p.text)).join("") ?? null;
const answer = (search_text: string, cuisines: string[] = [], words?: string[]) => ({
  parse: { search_text, include: cuisines.map((value) => ({ type: "cuisine" as const, value })), exclude: [], ignored: [], no_data: [], hard: false },
  matched: words ? { words, need: 1 } : null,
}) as Pick<SearchResponse, "parse" | "matched">;

test("the words are the ones matched, else what the query came down to", () => {
  assert.deepEqual(whyTerms("best soup dumplings nyc", answer("soup dumplings")), ["soup", "dumplings"]);
  assert.deepEqual(whyTerms("quiet thai", answer("quiet", ["Thai"])), ["quiet", "thai"]);
  assert.deepEqual(whyTerms("x", answer("soup dumplings", [], ["dumplings"])), ["dumplings"]);
  assert.deepEqual(whyTerms("where to eat", answer("")), []);
});

test("the sentence with most of the words is shown, wherever it is", () => {
  assert.equal(text(["Went on Friday with friends. The soup dumplings were unreal! Service was slow.", "Good dumplings."], ["soup", "dumplings"]), "The [soup] [dumplings] were unreal!");
});

test("one or many of a thing is the same thing, and a part of a word is not a word", () => {
  assert.equal(text(["That one dumpling is worth the whole trip."], ["dumplings"]), "That one [dumpling] is worth the whole trip.");
  assert.equal(text(["Chocolate cake to share, and we ate late."], ["ate"]), "Chocolate cake to share, and we [ate] late.");
  assert.equal(text(["Go to Katz’s for the pastrami, always."], ["katzs", "katz's"]), "Go to [Katz’s] for the pastrami, always.");
});

test("a long sentence is cut at words round the match, to about two lines", () => {
  const long = `${"we walked a very long way and ".repeat(6)}the pastrami was perfect ${"and then we walked all the way home again ".repeat(5)}`;
  const got = text([long], ["pastrami"]) as string;
  assert.match(got, /^….*\[pastrami\].*…$/);
  assert.ok(got.length < 104, String(got.length));
});

test("with none of the words it is how the closest comment starts, without Reddit's markup", () => {
  assert.equal(text(["> someone else said this\n\n**Yes.** The [garden](https://x.co/a) is lovely &amp; calm in June. More."], ["quiet"]), "The garden is lovely & calm in June.");
  assert.equal(text([null, "", "https://x.co"], ["quiet"]), null);
  assert.equal(text(["Yes."], []), "Yes.");
});
