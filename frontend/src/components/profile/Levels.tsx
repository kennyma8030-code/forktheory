import type { KeyboardEvent } from "react";
import { LEVELS, levelDots } from "../../lib/mine";
import { Smile } from "../ui/Smile";

/** The arrow keys move along a row of answers, which the Tab key passes in
 *  one step. Moving does not choose: a rating is not changed on the way to
 *  another. */
function walk(e: KeyboardEvent<HTMLElement>): void {
  const by = ["ArrowRight", "ArrowDown"].includes(e.key) ? 1 : ["ArrowLeft", "ArrowUp"].includes(e.key) ? -1 : 0;
  if (!by) return;
  e.preventDefault();
  const all = [...e.currentTarget.querySelectorAll<HTMLElement>("button")];
  all[(all.indexOf(document.activeElement as HTMLElement) + by + all.length) % all.length]?.focus();
}

interface Props {
  label: string;
  level: number | null;
  onPick: (level: number) => void;
}

/** The one the Tab key stops at: the answer given, or the first. */
const stop = (level: number | null, i: number) => (i === (level == null ? 0 : level + 2) ? 0 : -1);

/** Five faces from Bad to Great, each with its word. */
export function Faces({ label, level, onPick, size }: Props & { size: number }) {
  return (
    <div className="faces" role="radiogroup" aria-label={label} onKeyDown={walk}>
      {LEVELS.map((l, i) => (
        <button
          key={l.level} type="button" role="radio" aria-checked={level === l.level} tabIndex={stop(level, i)}
          className={levelDots(l.level)?.tone} onClick={() => onPick(l.level)}
        >
          <Smile level={l.level} size={size} />
          <span>{l.label}</span>
        </button>
      ))}
    </div>
  );
}

/** Five dots to press, filled as far as the answer. */
export function DotPick({ label, level, onPick }: Props) {
  const dots = levelDots(level);
  return (
    <span className={`dot-pick ${dots?.tone ?? ""}`} role="radiogroup" aria-label={label} onKeyDown={walk}>
      {LEVELS.map((l, i) => (
        <button
          key={l.level} type="button" role="radio" aria-checked={level === l.level} aria-label={l.label} tabIndex={stop(level, i)}
          className={dots && i < dots.n ? "on" : undefined} onClick={() => onPick(l.level)}
        >
          <span />
        </button>
      ))}
    </span>
  );
}

/** A lesser rating to look at: its five dots, empty where nothing was said. */
export function Dots({ level }: { level: number | null }) {
  const dots = levelDots(level);
  return (
    <svg className={`dots ${dots?.tone ?? ""}`} aria-hidden="true" width="58" height="10" viewBox="0 0 58 10">
      {LEVELS.map((l, i) => <circle key={l.level} className={dots && i < dots.n ? "on" : undefined} cx={5 + i * 12} cy="5" r="4" />)}
    </svg>
  );
}
