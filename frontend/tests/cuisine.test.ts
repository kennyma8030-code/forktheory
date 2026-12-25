import assert from "node:assert/strict";
import { test } from "node:test";
import { cuisineKind } from "../src/lib/cuisine.ts";
import { FOOD_ART, dishFood } from "../src/lib/food.ts";

test("neighbouring cuisines share one kind, and so one icon", () => {
  for (const c of ["Lebanese", "Iranian", "Middle Eastern"]) assert.equal(cuisineKind(c), "middleeastern");
  assert.equal(cuisineKind("Tex-Mex"), "mexican");
  assert.equal(cuisineKind("  pizza "), "pizza");
});

test("a label folded into nothing, or no label, is the plain fork and knife", () => {
  for (const c of ["Fusion", "Other", "Something New", "", null, undefined]) assert.equal(cuisineKind(c), "other");
});

test("foods nobody would take for each other have icons of their own", () => {
  const apart = ["Bagels/Pretzels", "Sandwiches", "French", "Spanish", "Bar", "Thai", "Vietnamese", "Donuts", "Frozen Desserts", "Bakery Products/Desserts", "Barbecue", "Steakhouse", "American", "New American", "Hamburgers", "Fusion"];
  assert.equal(new Set(apart.map((c) => FOOD_ART[cuisineKind(c)])).size, apart.length);
  assert.deepEqual(["Everything bagel", "Pastrami sandwich", "Pork ribs", "Ribeye steak", "Pho"].map((d) => dishFood(d)), ["bagel", "sandwich", "barbecue", "steak", "vietnamese"]);
});

test("every kind has an icon", () => {
  for (const c of ["American", "Japanese", "Bar", "Ethiopian", "New American", null]) assert.ok(FOOD_ART[cuisineKind(c)].startsWith("<"));
});
