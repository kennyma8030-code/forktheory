// Night or day: which palette the whole app, map included, is drawn in.
// The choice is the reader's and outlives a reload, so it is kept in the
// browser's storage. Until there is one the app follows the device, as it does
// in a browser that will not keep it (a private window, blocked storage). Pure apart
// from the storage it is handed, so it can be tested (frontend/tests).

export type Theme = "night" | "day";
/** What the reader asked for: one of the two, or whichever their device is
 *  set to. Only settings offers the third; the switch in a bar picks a side. */
export type ThemeChoice = Theme | "system";
export const THEME_CHOICES: ThemeChoice[] = ["night", "day", "system"];

export const THEME_KEY = "theme";
export const DEFAULT_THEME: ThemeChoice = "system";

/** The part of Storage this reads and writes, so a test can hand it a Map. */
export interface ThemeStore {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

/** The choice kept in `store`, or the device's when there is none, it is
 *  not one of the three, or the store cannot be read at all. */
export function loadTheme(store: ThemeStore | null | undefined): ThemeChoice {
  try {
    const kept = store?.getItem(THEME_KEY);
    return THEME_CHOICES.includes(kept as ThemeChoice) ? (kept as ThemeChoice) : DEFAULT_THEME;
  } catch {
    return DEFAULT_THEME;
  }
}

/** The palette a choice comes to, given whether the device is set light. */
export const themeOf = (choice: ThemeChoice, deviceLight: boolean): Theme =>
  choice === "system" ? (deviceLight ? "day" : "night") : choice;

/** Asks the device, where there is one to ask. The script in index.html asks
 *  the same question before the first paint. */
export const DEVICE_LIGHT = "(prefers-color-scheme: light)";

/** Keeps the choice where it can; where it cannot, it lasts until the page closes. */
export function saveTheme(store: ThemeStore | null | undefined, theme: ThemeChoice): void {
  try {
    store?.setItem(THEME_KEY, theme);
  } catch {
    // Storage that refuses a write is not worth an error the reader would see.
  }
}

export const otherTheme = (theme: Theme): Theme => (theme === "night" ? "day" : "night");

/** What the switch says it will do, which is also its accessible name. */
export const themeLabel = (theme: Theme): string =>
  theme === "night" ? "Switch everything to day" : "Switch everything to night";

/** The browser's storage, or null where even asking for it throws. */
export function browserStore(): ThemeStore | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

/** Puts the theme on <html>, where every token is defined (styles/tokens.css),
 *  and gives the browser's own chrome (the address bar on a phone) the
 *  theme's ground, read back from the tokens as the map's colours are. */
export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  root.dataset.theme = theme;
  const ground = getComputedStyle(root).getPropertyValue("--ground").trim();
  if (ground) document.querySelector('meta[name="theme-color"]')?.setAttribute("content", ground);
}
