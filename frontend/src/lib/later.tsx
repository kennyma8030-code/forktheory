import { useEffect, useState, type ComponentType, type ReactNode } from "react";

const AGAIN = "nyceats.reloaded";
const AGAIN_MS = 60_000;

/** Loads the page afresh, unless that has just been tried and did not help. */
function startOver(): void {
  try {
    if (Date.now() - Number(sessionStorage.getItem(AGAIN) ?? 0) < AGAIN_MS) return;
    sessionStorage.setItem(AGAIN, String(Date.now()));
  } catch {
    return; // Nowhere to remember it by, so it could go on for ever.
  }
  window.location.reload();
}

/**
 * A part of the page whose code comes apart from the first screen's, so that
 * the list is not kept waiting for what it does not need. `wait` is drawn
 * until it has come.
 *
 * React's own lazy() always shows its fallback once, even for code that is
 * already here, which would be a blink on every first opening. This draws a
 * part that has come at once, so that one read ahead (App.tsx readAhead)
 * opens exactly as if it had been there from the start.
 *
 * Code that is needed and cannot be fetched is most likely a page left open
 * since before a deploy, whose files are gone. The page is loaded again, once.
 */
export function later<P extends object>(load: () => Promise<ComponentType<P>>, wait: ReactNode = null) {
  let Part: ComponentType<P> | null = null;
  let coming: Promise<void> | null = null;
  const read = (): Promise<void> => (coming ??= load().then(
    (part) => void (Part = part),
    // Asked for again the next time it is needed.
    () => void (coming = null),
  ));
  function Later(props: P) {
    const [, draw] = useState(0);
    useEffect(() => {
      if (Part) return;
      let here = true;
      void read().then(() => {
        if (!here) return;
        if (Part) draw((n) => n + 1);
        else startOver();
      });
      return () => {
        here = false;
      };
    }, []);
    return Part ? <Part {...props} /> : <>{wait}</>;
  }
  return Object.assign(Later, { read });
}
