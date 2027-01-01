// Night or day: what the switch says, and what survives a reload when the
// browser's storage works and when it does not. Run with `npm test`.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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

test("a first visit follows the device", () => {
  assert.equal(DEFAULT_THEME, "system");
  assert.equal(loadTheme(memory()), "system");
  assert.equal(loadTheme(null), "system");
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

test("a value that is not a theme, or storage that throws, follows the device without an error", () => {
  const store = memory();
  store.setItem(THEME_KEY, "sepia");
  assert.equal(loadTheme(store), "system");
  assert.equal(loadTheme(broken), "system");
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

// Each page sets the theme in a script of its own, before its first paint, so
// the rule is written out once per page and has to say what the app says.
test("every page opens in the theme the app would", () => {
  const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
  const pages = [
    read("../index.html"),
    ...["terms", "privacy", "contact"].map((name) => read(`../public/${name}.html`)),
    read("../../app/routers/password.py").replaceAll("{{", "{").replaceAll("}}", "}"),
  ];
  for (const page of pages) {
    const script = /<script>([\s\S]*?)<\/script>/.exec(page)![1];
    for (const kept of [null, "day", "night", "system", "sepia", "blocked"]) for (const light of [true, false]) {
      const root = { dataset: {} as Record<string, string>, setAttribute: (_: string, v: string) => void (root.dataset.theme = v) };
      const store = kept === "blocked" ? broken : { ...memory(), getItem: () => kept };
      new Function("localStorage", "matchMedia", "document", script)(
        store, () => ({ matches: light }), { documentElement: root, querySelector: () => ({ setAttribute: () => {} }) },
      );
      assert.equal(root.dataset.theme ?? "night", themeOf(loadTheme(store), light), `${kept}, ${light ? "light" : "dark"} device`);
    }
  }
});
