import { useEffect, useState } from "react";
import type { IconName } from "../../lib/icons";
import { Icon } from "../Icon";

interface Note {
  icon: IconName;
  words: string;
  undo?: () => void;
}

let tell: ((n: Note) => void) | null = null;

/** Says what just happened, for a few seconds, with a way to take it back
 *  where there is one. */
export const toast = (icon: IconName, words: string, undo?: () => void) => tell?.({ icon, words, undo });

const STAYS_MS = 4200;

/** Where toasts appear: drawn once, by App. */
export function Toaster() {
  const [note, setNote] = useState<Note | null>(null);
  const [on, setOn] = useState(false);
  useEffect(() => {
    let frame = 0;
    tell = (n) => {
      setNote(n);
      // Off for a frame, so that one toast after another is seen to arrive.
      setOn(false);
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => { frame = requestAnimationFrame(() => setOn(true)); });
    };
    return () => {
      tell = null;
      cancelAnimationFrame(frame);
    };
  }, []);
  useEffect(() => {
    if (!on) return;
    const t = window.setTimeout(() => setOn(false), STAYS_MS);
    return () => window.clearTimeout(t);
  }, [on]);
  return (
    <div className={on ? "toast on" : "toast"} role="status">
      {note && (
        <>
          <Icon name={note.icon} size={17} />
          <span>{note.words}</span>
          {note.undo && <button type="button" onClick={() => { note.undo?.(); setOn(false); }}>Undo</button>}
        </>
      )}
    </div>
  );
}
