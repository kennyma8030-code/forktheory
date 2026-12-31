import { useEffect, useRef, type RefObject } from "react";
import { restAt, type Rest, type Stops } from "../lib/layout";

/** Moved less than this, a press is a tap and not a drag. Under the distance
 *  at which a browser takes a touch for a scroll of its own. */
const SLOP = 5;
/** What moves by itself inside the sheet, and is left to. */
const KEEPS = ".dd-menu, .omni-b, .sb";

interface Hold {
  x: number;
  y: number;
  from: number;
  at: number;
  lastY: number;
  lastT: number;
  speed: number;
  moved: boolean;
  /** The list the press is on, which may have a scroll of its own to do. */
  list: Element | null;
}

/**
 * Lets a phone's sheet be dragged by any part of it, a finger's or a mouse's.
 * The list under the finger scrolls only once the sheet is all the way up,
 * and pulled down from its top it brings the sheet with it, so one movement
 * never does both. Listened to outside React, because a touch has to be
 * claimed before the browser scrolls with it, which React's own passive
 * listeners cannot do, and the height is written to the page itself while it
 * moves, because drawing the app again for every move could not keep up.
 */
export function useSheet(col: RefObject<HTMLElement>, on: boolean, rest: Rest, stops: Stops, onRest: (rest: Rest) => void) {
  const now = useRef({ rest, stops, onRest });
  now.current = { rest, stops, onRest };
  useEffect(() => {
    const el = col.current, shell = el?.closest<HTMLElement>(".shell");
    if (!on || !el || !shell) return;
    let held: Hold | null = null;
    // The click that ends a drag is not a tap on what it ended over.
    let swallow = false;

    const begin = (x: number, y: number, t: number, target: Element) => {
      swallow = false;
      const from = el.getBoundingClientRect().height;
      held = target.closest(KEEPS) ? null : { x, y, from, at: from, lastY: y, lastT: t, speed: 0, moved: false, list: target.closest(".scroll") };
    };
    /** Whether the move is the sheet's. */
    const move = (x: number, y: number, t: number): boolean => {
      const h = held, { stops: s } = now.current;
      if (!h) return false;
      if (!h.moved) {
        const dx = x - h.x, dy = y - h.y;
        if (Math.hypot(dx, dy) < SLOP) return false;
        const others = dy < 0 ? h.from >= s.full - 1 : (h.list?.scrollTop ?? 0) > 0;
        if (Math.abs(dx) > Math.abs(dy) || others) {
          held = null;
          return false;
        }
        h.moved = swallow = true;
        shell.dataset.drag = "";
      }
      h.at = Math.max(s.peek, Math.min(s.full, h.from + h.y - y));
      shell.style.setProperty("--sheet-h", `${h.at}px`);
      if (t > h.lastT) h.speed = (y - h.lastY) / (t - h.lastT);
      h.lastY = y;
      h.lastT = t;
      return true;
    };
    const end = (t: number, kept = false) => {
      const h = held, { rest: was, stops: s, onRest: tell } = now.current;
      held = null;
      if (!h?.moved) return;
      // A finger that stopped before it let go was not flicking.
      const to = kept ? was : restAt(h.at, s, t - h.lastT > 80 ? 0 : h.speed);
      delete shell.dataset.drag;
      shell.style.setProperty("--sheet-h", `${s[to]}px`);
      if (to !== was) tell(to);
    };

    const touchStart = (e: TouchEvent) => {
      if (e.touches.length > 1) return end(e.timeStamp, true);
      begin(e.touches[0].clientX, e.touches[0].clientY, e.timeStamp, e.target as Element);
    };
    const touchMove = (e: TouchEvent) => {
      // The browser is scrolling with it already.
      if (!e.cancelable && !held?.moved) held = null;
      if (move(e.touches[0].clientX, e.touches[0].clientY, e.timeStamp) && e.cancelable) e.preventDefault();
    };
    const touchEnd = (e: TouchEvent) => end(e.timeStamp);
    const touchCancel = (e: TouchEvent) => end(e.timeStamp, true);

    const mouseDown = (e: PointerEvent) => {
      const target = e.target as Element;
      // A mouse dragged over words being typed selects them.
      if (e.pointerType === "touch" || e.button !== 0 || target.closest("textarea, input")) return;
      begin(e.clientX, e.clientY, e.timeStamp, target);
    };
    const mouseMove = (e: PointerEvent) => {
      if (e.pointerType !== "touch" && move(e.clientX, e.clientY, e.timeStamp)) window.getSelection()?.removeAllRanges();
    };
    const mouseUp = (e: PointerEvent) => e.pointerType !== "touch" && end(e.timeStamp);
    const mouseCancel = (e: PointerEvent) => e.pointerType !== "touch" && end(e.timeStamp, true);
    const dragStart = (e: DragEvent) => e.preventDefault();
    const click = (e: MouseEvent) => {
      // One pressed with the keyboard is no part of a drag.
      if (!swallow || e.detail === 0) return;
      swallow = false;
      e.preventDefault();
      e.stopPropagation();
    };

    const off = new AbortController(), { signal } = off;
    el.addEventListener("touchstart", touchStart, { passive: true, signal });
    el.addEventListener("touchmove", touchMove, { passive: false, signal });
    el.addEventListener("touchend", touchEnd, { signal });
    el.addEventListener("touchcancel", touchCancel, { signal });
    el.addEventListener("pointerdown", mouseDown, { signal });
    window.addEventListener("pointermove", mouseMove, { signal });
    window.addEventListener("pointerup", mouseUp, { signal });
    window.addEventListener("pointercancel", mouseCancel, { signal });
    el.addEventListener("dragstart", dragStart, { signal });
    el.addEventListener("click", click, { capture: true, signal });
    return () => {
      off.abort();
      delete shell.dataset.drag;
    };
  }, [col, on]);
}
