import { useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";
import { LEVELS, levelLabel, levelStep } from "../../lib/mine";
import { LevelWord } from "../ui/LevelWord";

const LAST = LEVELS.length - 1;
/** How far along the bar a step is, from 0 to 1. */
const along = (step: number) => ({ "--at": step / LAST }) as CSSProperties;

interface Props {
  label: string;
  level: number | null;
  /** `done` is false for a step taken with the arrow keys, which may not be
   *  the last. A lesser rating is taken back with null. */
  onPick: (level: number | null, done: boolean) => void;
  /** One of the lesser ratings: a small bar with its word before it, which
   *  can be taken back by pressing where it already stands. */
  lesser?: boolean;
}

/**
 * A bar that slides from Awful to Great, one step at a time. It follows the
 * finger and answers when it is let go, so that sliding past a step does not
 * choose it. Until it is answered it stands at the start with no colour.
 */
export function Slide({ label, level, onPick, lesser }: Props) {
  const bar = useRef<HTMLSpanElement>(null);
  // Where the finger has it, while it is held, and whether it has moved.
  const [held, setHeld] = useState<number | null>(null);
  const moved = useRef(false);
  const now = held ?? level;
  const step = now === null ? null : now - LEVELS[0].level;

  const under = (e: PointerEvent): number => {
    const r = bar.current!.getBoundingClientRect();
    // The first and last steps are half the bar's thickness in from its ends.
    const share = (e.clientX - r.left - r.height / 2) / (r.width - r.height);
    return LEVELS[Math.max(0, Math.min(LAST, Math.round(share * LAST)))].level;
  };
  const onDown = (e: PointerEvent<HTMLElement>) => {
    if (e.button !== 0 || !e.isPrimary) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    moved.current = false;
    setHeld(under(e));
  };
  const onMove = (e: PointerEvent) => {
    if (held === null) return;
    const at = under(e);
    if (at === held) return;
    moved.current = true;
    setHeld(at);
  };
  const onUp = () => {
    if (held === null) return;
    setHeld(null);
    onPick(lesser && !moved.current && held === level ? null : held, true);
  };
  const onKey = (e: KeyboardEvent) => {
    const to = e.key === "ArrowRight" || e.key === "ArrowUp" ? (step ?? -1) + 1
      : e.key === "ArrowLeft" || e.key === "ArrowDown" ? (step ?? 1) - 1
      : e.key === "Home" ? 0 : e.key === "End" ? LAST : null;
    if (to !== null) {
      e.preventDefault();
      const next = Math.max(0, Math.min(LAST, to));
      if (next !== step) onPick(LEVELS[next].level, false);
    } else if (e.key === "Enter" && level !== null) {
      e.preventDefault();
      onPick(level, true);
    } else if (lesser && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault();
      onPick(null, true);
    }
  };

  return (
    <span
      className={["slide", lesser ? "lesser" : "", levelStep(now)?.tone ?? "unset", held === null ? "" : "held"].filter(Boolean).join(" ")}
      role="slider" tabIndex={0} aria-label={label} aria-valuemin={0} aria-valuemax={LEVELS.length} aria-valuenow={step === null ? 0 : step + 1}
      aria-valuetext={levelLabel(now) ?? "Not rated"}
      onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={() => setHeld(null)} onKeyDown={onKey}
    >
      {lesser && now !== null && <LevelWord level={now} />}
      <span className="lbar" ref={bar}>
        {LEVELS.map((l, i) => <i key={l.level} className="lbar-step" style={along(i)} />)}
        <span className="lbar-on" style={along(step ?? 0)}><i /></span>
      </span>
      {!lesser && (
        <span className="slide-l" aria-hidden="true">
          {LEVELS.map((l) => <span key={l.level} className={l.level === now ? "lvl" : undefined}>{l.label}</span>)}
        </span>
      )}
    </span>
  );
}

/** A lesser rating to look at: the same bar, empty where nothing was said. */
export function Bar({ level }: { level: number | null }) {
  const at = levelStep(level);
  return <span className={`lbar seen ${at?.tone ?? ""}`} aria-hidden="true">{at && <span className="lbar-on" style={along(at.n - 1)} />}</span>;
}
