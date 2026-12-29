// What the search bar does with a line of text. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { isQuestion, namesPlace } from "../src/lib/line.ts";

test("a few words are looked for", () => {
  for (const s of ["", "ramen", "ramen east village", "quiet date spot in brooklyn", "Katz's Delicatessen", "best tacos in queens", "which wich", "cheap sushi, not midtown", "omakase under $100"]) {
    assert.equal(isQuestion(s), false, s);
  }
});

test("a question, or somebody talking, gets an answer", () => {
  for (const s of [
    "is lucali worth the wait", "Where can I take my parents?", "pizza?? or bagels", "my dad hates noise and wants a good steak", "lucali vs di fara",
    "hey where should we eat", "looking for a birthday dinner", "first time in the city, staying in soho, love spicy food",
  ]) {
    assert.equal(isQuestion(s), true, s);
  }
});

test("a restaurant's name, or a good start of it, opens it, and a dish does not", () => {
  const katz = { name: "Katz's Delicatessen", exact: false };
  assert.equal(namesPlace("katz", katz, false), true);
  assert.equal(namesPlace("Katz’s deli", katz, false), true);
  assert.equal(namesPlace("kat", katz, false), false);
  assert.equal(namesPlace("deli", katz, false), false);
  // By another spelling people type for it.
  assert.equal(namesPlace("the deli", { ...katz, exact: true }, false), true);
  assert.equal(namesPlace("ramen", { name: "Ramen Ishida", exact: false }, true), false);
  assert.equal(namesPlace("pho", { name: "Pho", exact: true }, true), false);
});
