import assert from "node:assert/strict";
import { test } from "node:test";
import { sharedWords, wordsOf } from "../src/lib/similar.ts";

test("the words two places share read as one line", () => {
  assert.equal(sharedWords([{ here: "pastrami", there: "pastrami" }, { here: "jewish deli", there: "jewish deli" }]), "Pastrami, jewish deli");
});

test("where the words differ the card says the match's own", () => {
  const reasons = [{ here: "delicatessen", there: "jewish deli" }];
  assert.equal(sharedWords(reasons), "Jewish deli");
  assert.deepEqual(wordsOf(reasons, "here"), ["delicatessen"]);
  assert.deepEqual(wordsOf(reasons, "there"), ["jewish deli"]);
});

test("a word that explains the match twice is said once", () => {
  const reasons = [{ here: "udon", there: "noodles" }, { here: "ramen", there: "noodles" }];
  assert.equal(sharedWords(reasons), "Noodles");
  assert.deepEqual(wordsOf(reasons, "here"), ["udon", "ramen"]);
});

test("no reasons is an empty line and not a crash", () => assert.equal(sharedWords([]), ""));
