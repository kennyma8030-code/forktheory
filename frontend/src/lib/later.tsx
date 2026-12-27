import { useEffect, useRef, useState, type ComponentType, type ReactNode } from "react";

const AGAIN = "nyceats.reloaded";
const AGAIN_MS = 60_000;

/** The waits before each further try, in ms: a connection that blinked is
 *  back by the second. */
const WAITS = [800, 3000];

/** Loads the page afresh, unless that has just been tried and did not help.
 *  Only once the server has answered for the page itself: without a
 *  connection a reload would put the browser's own error in the place of a
 *  page that works but for one part. */
async function startOver(): Promise<void> {
  try {
    if (Date.now() - Number(sessionStorage.getItem(AGAIN) ?? 0) < AGAIN_MS) return;
    const there = await fetch(window.location.pathname + window.location.search, { cache: "no-cache" });
    if (!there.ok) return;
    sessionStorage.setItem(AGAIN, String(Date.now()));
  } catch {
    return; // Out of reach; or nowhere to remember it by, and it could go on for ever.
  }
  window.location.reload();
}

/** Stands where the part would. */
function Missing({ onAgain }: { onAgain: () => void }) {
  const again = useRef(onAgain);
  again.current = onAgain;
  useEffect(() => {
    const back = () => again.current();
    window.addEventListener("online", back);
    return () => window.removeEventListener("online", back);
  }, []);
  return (
    <div className="part-miss" role="alert">
      <span>{navigator.onLine ? "This part of the page could not be loaded" : "You are offline, so this part could not be loaded"}</span>
      <button type="button" className="btn" onClick={onAgain}>Try again</button>
    </div>
  );
}

/**
 * A part of the page whose code comes apart from the first screen's, so that
 * the list is not kept waiting for what it does not need. `wait` is drawn
 * until it has come. `quiet` is for one that nobody would miss.
 *
 * React's own lazy() always shows its fallback once, even for code that is
 * already here, which would be a blink on every first opening. This draws a
 * part that has come at once, so that one read ahead (App.tsx readAhead)
 * opens exactly as if it had been there from the start.
 *
 * Code that is needed and does not come is tried twice more. If it still does
 * not, it is most likely a page left open since before a deploy, whose files
 * are gone, and the page is loaded again, once; and where that is no help
 * either, the reader is told, and can try again.
 */
export function later<P extends object>(load: () => Promise<ComponentType<P>>, { wait = null, quiet = false }: { wait?: ReactNode; quiet?: boolean } = {}) {
  let Part: ComponentType<P> | null = null;
  let coming: Promise<void> | null = null;
  const read = (): Promise<void> => (coming ??= load().then(
    (part) => void (Part = part),
    // Asked for again the next time it is needed.
    () => void (coming = null),
  ));
  function Later(props: P) {
    const [, draw] = useState(0);
    const [tried, setTried] = useState(0);
    const [missing, setMissing] = useState(false);
    useEffect(() => {
      if (Part) return;
      let here = true;
      void (async () => {
        await read();
        for (const ms of WAITS) {
          if (Part || !here) break;
          await new Promise((r) => setTimeout(r, ms));
          if (here) await read();
        }
        if (!here) return;
        if (Part) return draw((n) => n + 1);
        if (quiet) return;
        setMissing(true);
        await startOver();
      })();
      return () => {
        here = false;
      };
    }, [tried]);
    if (Part) return <Part {...props} />;
    return missing ? <Missing onAgain={() => { setMissing(false); setTried((n) => n + 1); }} /> : <>{wait}</>;
  }
  return Object.assign(Later, { read });
}
