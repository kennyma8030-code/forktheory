import { useCallback, useLayoutEffect, useState, type RefObject } from "react";
import { calm } from "../lib/motion";

/** Which way a row that slides sideways still goes on, for the fades and the
 *  buttons at its ends, and what those buttons do. `of` is what is in the
 *  row: when that changes the row is measured again. `wheels` lets a wheel
 *  slide it, for a row in a part of the page that does not itself scroll. */
export function useEdges(row: RefObject<HTMLElement>, of: unknown, wheels = false) {
  const [edge, setEdge] = useState({ l: false, r: false });
  useLayoutEffect(() => {
    const el = row.current;
    if (!el) return;
    const look = () => setEdge((was) => {
      const l = el.scrollLeft > 4, r = el.scrollLeft < el.scrollWidth - el.clientWidth - 4;
      return was.l === l && was.r === r ? was : { l, r };
    });
    look();
    const size = new ResizeObserver(look);
    size.observe(el);
    for (const c of el.children) size.observe(c);
    el.addEventListener("scroll", look, { passive: true });
    // A wheel slides the row. By hand, because React's own wheel listeners cannot stop the page's.
    const wheel = (e: WheelEvent) => {
      if (Math.abs(e.deltaY) <= Math.abs(e.deltaX) || el.scrollWidth <= el.clientWidth) return;
      el.scrollLeft += e.deltaY;
      e.preventDefault();
    };
    if (wheels) el.addEventListener("wheel", wheel, { passive: false });
    return () => {
      size.disconnect();
      el.removeEventListener("scroll", look);
      el.removeEventListener("wheel", wheel);
    };
  }, [row, of, wheels]);
  const slide = useCallback((way: 1 | -1) => {
    const el = row.current;
    el?.scrollBy({ left: way * el.clientWidth * 0.7, behavior: calm() ? "auto" : "smooth" });
  }, [row]);
  return { edge, slide };
}
