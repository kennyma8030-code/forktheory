import { useEffect, type MutableRefObject } from "react";
import { calm } from "../lib/motion";

/** Brings the open restaurant's card into sight in the list that `box`
 *  scrolls, when it was opened from the map or from another
 *  restaurant's panel. */
export function useReveal(box: MutableRefObject<HTMLDivElement | null>, selected: string | null) {
  useEffect(() => {
    const el = selected && box.current?.querySelector<HTMLElement>(`[data-key="${CSS.escape(selected)}"]`);
    if (!el || !box.current) return;
    const a = el.getBoundingClientRect(), b = box.current.getBoundingClientRect();
    if (a.top < b.top + 4 || a.bottom > b.bottom - 40) {
      box.current.scrollTo({ top: box.current.scrollTop + a.top - b.top - (b.height - a.height) / 3, behavior: calm() ? "auto" : "smooth" });
    }
  }, [box, selected]);
}
