import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { calm } from "../lib/motion";
import {
  DEVICE_LIGHT, applyTheme, browserStore, loadTheme, otherTheme, saveTheme, themeOf, type Theme, type ThemeChoice,
} from "../lib/theme";

export interface ThemeState {
  /** The palette on screen. */
  theme: Theme;
  /** What the reader asked for, which may be to follow their device. */
  choice: ThemeChoice;
  /** The switch in a bar: the other palette from the one on screen. */
  flip: () => void;
  choose: (choice: ThemeChoice) => void;
}

/**
 * Changes the theme so that the new one is seen to spread from `from`, the
 * control that asked for it. Where the browser cannot (or the reader wants
 * less movement) it simply changes.
 */
export function spread(from: Element | null, change: () => void): void {
  if (!from || calm() || typeof document.startViewTransition !== "function") return change();
  const b = from.getBoundingClientRect(), x = b.left + b.width / 2, y = b.top + b.height / 2;
  const far = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));
  const root = document.documentElement;
  root.classList.add("turning");
  // The browser pictures the page before and after this call, so React has to have drawn by its end.
  const turn = document.startViewTransition(() => flushSync(change));
  turn.ready.then(
    () => root.animate(
      { clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${far}px at ${x}px ${y}px)`] },
      { duration: 520, easing: "cubic-bezier(.4,0,.2,1)", pseudoElement: "::view-transition-new(root)" },
    ),
    () => {},
  );
  turn.finished.finally(() => root.classList.remove("turning"));
}

const deviceLight = () => typeof window !== "undefined" && window.matchMedia(DEVICE_LIGHT).matches;

/** The theme, and the ways to change it. The script in index.html has
 *  already put the kept one on the page before the first paint; this keeps
 *  <html>, the storage and the React tree agreeing after every change.
 *  Applied in a layout effect, so the map (which reads the tokens off <html>
 *  when its theme prop changes) always reads the new palette. */
export function useTheme(): ThemeState {
  const [choice, setChoice] = useState<ThemeChoice>(() => loadTheme(browserStore()));
  const [light, setLight] = useState(deviceLight);
  const theme = themeOf(choice, light);
  // Only a choice is kept: a first visit's following the device is the default, not a
  // choice, and writing it would pin the reader to it if the default ever changed.
  const chosen = useRef(false);
  useLayoutEffect(() => {
    applyTheme(theme);
    if (chosen.current) saveTheme(browserStore(), choice);
  }, [theme, choice]);
  // A device that turns light or dark while the page is open takes the page
  // with it, for a reader who asked to follow it.
  useEffect(() => {
    if (choice !== "system") return;
    const device = window.matchMedia(DEVICE_LIGHT);
    const onChange = () => setLight(device.matches);
    onChange();
    device.addEventListener("change", onChange);
    return () => device.removeEventListener("change", onChange);
  }, [choice]);
  const choose = useCallback((next: ThemeChoice) => {
    chosen.current = true;
    setChoice(next);
  }, []);
  const now = useRef(theme);
  now.current = theme;
  const flip = useCallback(() => choose(otherTheme(now.current)), [choose]);
  return { theme, choice, flip, choose };
}
