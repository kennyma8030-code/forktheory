import assert from "node:assert/strict";
import { test } from "node:test";
import { cuisineKind } from "../src/lib/cuisine.ts";
import { FOOD_ART } from "../src/lib/food.ts";

test("neighbouring cuisines share one kind, and so one icon", () => {
  for (const c of ["Greek", "Turkish", "Lebanese", "Mediterranean"]) assert.equal(cuisineKind(c), "mediterranean");
  assert.equal(cuisineKind("Tex-Mex"), "mexican");
  assert.equal(cuisineKind("  pizza "), "pizza");
});

test("a label folded into nothing, or no label, is the plain fork and knife", () => {
  for (const c of ["Fusion", "Other", "Something New", "", null, undefined]) assert.equal(cuisineKind(c), "other");
});

test("every kind has an icon", () => {
  for (const c of ["American", "Japanese", "Bar", "Ethiopian", null]) assert.ok(FOOD_ART[cuisineKind(c)].startsWith("<"));
});
