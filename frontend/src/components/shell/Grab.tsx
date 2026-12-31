import { useRef, type PointerEvent } from "react";
import { SHEET_PEEK, foldsTo, sheetHeight } from "../../lib/layout";

interface Props {
  /** The window's height, which the sheet is a share of. */
  height: number;
  /** The sheet is folded down to the search bar. */
  peek: boolean;
  onPeek: (peek: boolean) => void;
}

/** Moved less than this, a press is a tap and not a drag. */
const SLOP = 6;

/**
 * The handle on a phone's sheet: a tap folds the list away or brings it back,
 * and a drag takes the sheet along with the finger and leaves it at whichever
 * end it was let go nearer to, or flicked towards. The height is written to
 * the page itself while it is dragged, because drawing the app again for
 * every move of a finger would be too slow to follow it.
 */
export function Grab({ height, peek, onPeek }: Props) {
  const held = useRef<{ y: number; from: number; at: number; lastY: number; lastT: number; speed: number; moved: boolean; shell: HTMLElement } | null>(null);
  // The click that ends a drag is not a tap.
  const dragged = useRef(false);
  const full = sheetHeight(height, false);

  const down = (e: PointerEvent<HTMLButtonElement>) => {
    dragged.current = false;
    const shell = e.currentTarget.closest<HTMLElement>(".shell"), sheet = e.currentTarget.parentElement;
    if (!shell || !sheet || e.button !== 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const from = sheet.getBoundingClientRect().height;
    held.current = { y: e.clientY, from, at: from, lastY: e.clientY, lastT: e.timeStamp, speed: 0, moved: false, shell };
  };
  const move = (e: PointerEvent) => {
    const h = held.current;
    if (!h || (!h.moved && Math.abs(e.clientY - h.y) < SLOP)) return;
    h.moved = dragged.current = true;
    h.shell.dataset.drag = "";
    h.at = Math.max(SHEET_PEEK, Math.min(full, h.from + h.y - e.clientY));
    h.shell.style.setProperty("--sheet-h", `${h.at}px`);
    if (e.timeStamp > h.lastT) h.speed = (e.clientY - h.lastY) / (e.timeStamp - h.lastT);
    h.lastY = e.clientY;
    h.lastT = e.timeStamp;
  };
  const settle = (e: PointerEvent, kept: boolean) => {
    const h = held.current;
    held.current = null;
    if (!h?.moved) return;
    // A finger that stopped before it let go was not flicking.
    const speed = e.timeStamp - h.lastT > 80 ? 0 : h.speed;
    const to = kept ? peek : foldsTo(h.at, full, speed);
    delete h.shell.dataset.drag;
    h.shell.style.setProperty("--sheet-h", `${sheetHeight(height, to)}px`);
    if (to !== peek) onPeek(to);
  };
  return (
    <button
      type="button" className="grab" aria-expanded={!peek} aria-label={peek ? "Show the list" : "Hide the list"}
      onPointerDown={down} onPointerMove={move} onPointerUp={(e) => settle(e, false)} onPointerCancel={(e) => settle(e, true)}
      onClick={() => !dragged.current && onPeek(!peek)}
    />
  );
}
