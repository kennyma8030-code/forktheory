import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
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
  // Only a choice is kept: a first visit's night is the default, not a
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
