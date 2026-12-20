// Night or day: what the switch says, and what survives a reload when the
// browser's storage works and when it does not. Run with `npm test`.
import assert from "node:assert/strict";
import { test } from "node:test";
import { DEFAULT_THEME, THEME_KEY, loadTheme, otherTheme, saveTheme, themeLabel, themeOf, type ThemeStore } from "../src/lib/theme.ts";

const memory = (): ThemeStore & { kept: Map<string, string> } => {
  const kept = new Map<string, string>();
  return { kept, getItem: (k) => kept.get(k) ?? null, setItem: (k, v) => void kept.set(k, v) };
};
const broken: ThemeStore = {
  getItem: () => { throw new Error("SecurityError"); },
  setItem: () => { throw new Error("QuotaExceededError"); },
};

test("a first visit is night", () => {
  assert.equal(DEFAULT_THEME, "night");
  assert.equal(loadTheme(memory()), "night");
  assert.equal(loadTheme(null), "night");
});

test("the switch flips between the two and says where it goes", () => {
  assert.equal(otherTheme("night"), "day");
  assert.equal(otherTheme("day"), "night");
  assert.equal(themeLabel("night"), "Switch everything to day");
  assert.equal(themeLabel("day"), "Switch everything to night");
});

test("a chosen theme is what the next load reads", () => {
  const store = memory();
  saveTheme(store, "day");
  assert.equal(store.kept.get(THEME_KEY), "day");
  assert.equal(loadTheme(store), "day");
  saveTheme(store, "night");
  assert.equal(loadTheme(store), "night");
});

test("a value that is not a theme, or storage that throws, falls back to night without an error", () => {
  const store = memory();
  store.setItem(THEME_KEY, "sepia");
  assert.equal(loadTheme(store), "night");
  assert.equal(loadTheme(broken), "night");
  assert.doesNotThrow(() => saveTheme(broken, "day"));
});

test("following the device is a choice of its own, and comes to whichever the device is", () => {
  const store = memory();
  saveTheme(store, "system");
  assert.equal(loadTheme(store), "system");
  assert.equal(themeOf("system", true), "day");
  assert.equal(themeOf("system", false), "night");
  assert.equal(themeOf("day", false), "day");
});
