// A restaurant's comment search: splitting what was typed (the same cases
// as tests/test_find_terms.py, which holds the server's copy) and marking
// the matches. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { FIND_TERMS, findTerms, foldStart, marked } from "../src/lib/find.ts";

test("a search is split into words and quoted phrases, as the server splits it", () => {
  const cases: [string, string[]][] = [
    ["pastrami", ["pastrami"]],
    ["  cash   only ", ["cash", "only"]],
    ['"cash only" line', ["cash only", "line"]],
    ['say "worth  the wait" loudly', ["say", "worth the wait", "loudly"]],
    ["Wait wait WAIT", ["Wait"]],
    ["a an it", ["an", "it"]],
    ['"unclosed phrase', ["unclosed", "phrase"]],
    ['""', []],
    ["", []],
    ["100% _sure_", ["100%", "_sure_"]],
  ];
  for (const [text, want] of cases) assert.deepEqual(findTerms(text), want, text);
  const words = Array.from({ length: 20 }, (_, i) => `w${i}`);
  assert.deepEqual(findTerms(words.join(" ")), words.slice(0, FIND_TERMS));
});

test("matches are marked whatever their case, and overlaps joined", () => {
  assert.deepEqual(marked("The Pastrami is worth the wait.", ["pastrami", "wait"]), [
    { text: "The ", hit: false }, { text: "Pastrami", hit: true }, { text: " is worth the ", hit: false },
    { text: "wait", hit: true }, { text: ".", hit: false },
  ]);
  assert.deepEqual(marked("pastrami", ["past", "astra", "mi"]), [{ text: "pastrami", hit: true }]);
  assert.deepEqual(marked("nothing here", ["pastrami"]), [{ text: "nothing here", hit: false }]);
  assert.deepEqual(marked("anything", []), [{ text: "anything", hit: false }]);
  assert.deepEqual(marked("", ["x"]), [{ text: "", hit: false }]);
  // Characters a pattern would read specially are only themselves.
  assert.deepEqual(marked("50% off (today)", ["50%", "(today)"]).filter((p) => p.hit).map((p) => p.text), ["50%", "(today)"]);
});

test("a folded comment starts where its first match can be seen", () => {
  const long = `${"word ".repeat(200)}the pastrami was perfect ${"more ".repeat(50)}`;
  assert.equal(foldStart(long, ["pastrami"], 420), long.indexOf("pastrami") - 79);
  assert.equal(long.slice(foldStart(long, ["pastrami"], 420)).startsWith("word "), true);
  assert.equal(foldStart("pastrami first, then a long story", ["pastrami"], 420), 0);
  assert.equal(foldStart(long, ["missing"], 420), 0);
  assert.equal(foldStart(long, [], 420), 0);
});
