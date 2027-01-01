import { useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { LEVELS, levelStep } from "../../lib/mine";
import { LevelWord } from "../ui/LevelWord";

const LAST = LEVELS.length - 1;

interface Props {
  label: string;
  level: number | null;
  /** `done` is false for an answer taken with the arrow keys, which may not
   *  be the last. A lesser rating is taken back with null. */
  onPick: (level: number | null, done: boolean) => void;
  /** One of the lesser ratings: small blocks with their word before them,
   *  which can be taken back by pressing the one it stands at. */
  lesser?: boolean;
}

/**
 * Five blocks from Awful to Great, each one pressed to give its rating. They
 * are filled up to the answer in the answer's colour, and under a mouse up to
 * the block it is over, paler, to show what pressing would say.
 */
export function Blocks({ label, level, onPick, lesser }: Props) {
  const box = useRef<HTMLSpanElement>(null);
  const [over, setOver] = useState<number | null>(null);
  const now = over ?? level;
  const at = levelStep(now), n = at?.n ?? 0;
  const stands = level === null ? null : level - LEVELS[0].level;

  const pick = (to: number) => {
    // What was chosen is shown, and not what the mouse is still over.
    setOver(null);
    onPick(lesser && to === level ? null : to, true);
  };
  const onKey = (e: KeyboardEvent) => {
    const to = e.key === "ArrowRight" || e.key === "ArrowUp" ? (stands ?? -1) + 1
      : e.key === "ArrowLeft" || e.key === "ArrowDown" ? (stands ?? 1) - 1
      : e.key === "Home" ? 0 : e.key === "End" ? LAST : null;
    if (to !== null) {
      e.preventDefault();
      const next = Math.max(0, Math.min(LAST, to));
      box.current?.querySelectorAll("button")[next]?.focus();
      if (next !== stands) onPick(LEVELS[next].level, false);
    } else if (lesser && level !== null && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault();
      onPick(null, true);
    }
  };
  // A finger has nothing to be over before it presses.
  const onOver = (e: PointerEvent, to: number) => e.pointerType === "mouse" && setOver(to === level ? null : to);

  return (
    <span className={["blocks", lesser ? "lesser" : "", at?.tone ?? "", over === null ? "" : "over"].filter(Boolean).join(" ")} onKeyDown={onKey}>
      {lesser && now !== null && <LevelWord level={now} />}
      <span className="blocks-in" role="radiogroup" aria-label={label} ref={box} onPointerLeave={() => setOver(null)}>
        {LEVELS.map((l, i) => (
          <button
            key={l.level} type="button" role="radio" aria-checked={l.level === level} aria-label={l.label} tabIndex={i === (stands ?? 0) ? 0 : -1}
            onPointerEnter={(e) => onOver(e, l.level)} onClick={() => pick(l.level)}
          >
            <i className={i < n ? "block on" : "block"} />
            {!lesser && <span className={l.level === now ? "lvl" : undefined}>{l.label}</span>}
          </button>
        ))}
      </span>
    </span>
  );
}

/** A lesser rating to look at: the same blocks, empty where nothing was said. */
export function Bar({ level }: { level: number | null }) {
  const at = levelStep(level);
  return <span className={`blocks-seen ${at?.tone ?? ""}`} aria-hidden="true">{LEVELS.map((l, i) => <i key={l.level} className={i < (at?.n ?? 0) ? "block on" : "block"} />)}</span>;
}
