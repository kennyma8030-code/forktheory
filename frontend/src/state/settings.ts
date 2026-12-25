/**
 * The reader's settings, for the whole page. One store outside React, like
 * state/mine.ts: the settings page writes them and App reads them, and the
 * two share nothing worth threading them through. The rules are in
 * lib/settings.ts, which is tested; this file only moves them.
 */
import { useSyncExternalStore } from "react";
import { loadSettings, saveSettings, type Settings } from "../lib/settings";
import { browserStore } from "../lib/theme";

let state: Settings = loadSettings(browserStore());
const listeners = new Set<() => void>();

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};
const snapshot = () => state;
/** The settings as they are now, for what is not drawn from them. */
export const settingsNow = snapshot;

export function setSettings(patch: Partial<Settings>): void {
  state = { ...state, ...patch };
  saveSettings(browserStore(), state);
  listeners.forEach((l) => l());
}

export const useSettings = (): Settings => useSyncExternalStore(subscribe, snapshot, snapshot);
