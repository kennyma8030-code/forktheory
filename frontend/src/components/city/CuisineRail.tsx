import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { FacetValue } from "../../api/types";
import { cuisineKind, cuisineLabel } from "../../lib/cuisine";
import { calm } from "../../lib/motion";
import { Icon } from "../Icon";
import { Food } from "../ui/Food";

interface Props {
  /** The city's cuisines, most places first; null until they come. */
  cuisines: FacetValue[] | null;
  value: string;
  onPick: (cuisine: string) => void;
}

/** Enough to slide through. The rest are a handful of places each. */
const SHOWN = 32;

/** The city's cuisines in a row that slides: one tap keeps the list to one,
 *  and a tap on the chosen one gives them all back. */
export function CuisineRail({ cuisines, value, onPick }: Props) {
  const rail = useRef<HTMLDivElement>(null);
  const [edge, setEdge] = useState({ l: false, r: false });
  const [on, setOn] = useState({ x: 0, w: 0 });
  const kinds = useMemo(() => {
    // "Other" is what the licences call a place they could not place.
    const top = (cuisines ?? []).filter((c) => c.name !== "Other").slice(0, SHOWN).map((c) => c.name);
    // A link can name one from further down: it is shown, or nothing would say what is chosen.
    return value && !top.includes(value) ? [value, ...top] : top;
  }, [cuisines, value]);

  useLayoutEffect(() => {
    const el = rail.current;
    if (!el) return;
    const look = () => {
      setEdge((was) => {
        const l = el.scrollLeft > 4, r = el.scrollLeft < el.scrollWidth - el.clientWidth - 4;
        return was.l === l && was.r === r ? was : { l, r };
      });
      const b = el.querySelector<HTMLElement>('[aria-pressed="true"]'), w = b?.querySelector<HTMLElement>(".kind-w");
      if (b && w) {
        const wide = Math.max(w.offsetWidth, 30), x = b.offsetLeft + (b.offsetWidth - wide) / 2;
        setOn((was) => (was.x === x && was.w === wide ? was : { x, w: wide }));
      }
    };
    look();
    const size = new ResizeObserver(look);
    size.observe(el);
    for (const c of el.children) size.observe(c);
    el.addEventListener("scroll", look, { passive: true });
    return () => {
      size.disconnect();
      el.removeEventListener("scroll", look);
    };
  }, [kinds, value]);

  // The chosen one is brought into sight, however it came to be chosen.
  useEffect(() => {
    const el = rail.current, b = el?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (el && b) el.scrollTo({ left: b.offsetLeft - (el.clientWidth - b.offsetWidth) / 2, behavior: calm() ? "auto" : "smooth" });
  }, [value, kinds.length]);

  // A wheel slides the row. By hand, because React's own wheel listeners cannot stop the page's.
  useEffect(() => {
    const el = rail.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      if (Math.abs(e.deltaY) <= Math.abs(e.deltaX) || el.scrollWidth <= el.clientWidth) return;
      el.scrollLeft += e.deltaY;
      e.preventDefault();
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, []);

  const slide = (way: number) => rail.current?.scrollBy({ left: way * rail.current.clientWidth * 0.7, behavior: calm() ? "auto" : "smooth" });
  return (
    <div className="rail-wrap">
      <div className={`rail-in${edge.l ? " l" : ""}${edge.r ? " r" : ""}`}>
        <div className="rail" role="group" aria-label="Cuisine" ref={rail}>
          <button type="button" className="kind" aria-pressed={!value} onClick={() => onPick("")}>
            <span className="kind-i"><Food kind="all" size={30} /></span><span className="kind-w">All</span>
          </button>
          {kinds.map((k) => (
            <button key={k} type="button" className="kind" aria-pressed={k === value} onClick={() => onPick(k === value ? "" : k)}>
              <span className="kind-i"><Food kind={cuisineKind(k)} size={30} /></span><span className="kind-w">{cuisineLabel(k) || k}</span>
            </button>
          ))}
          {!cuisines && Array.from({ length: 6 }, (_, i) => <span key={i} className="kind kind-skel" aria-hidden="true"><span className="skel" /></span>)}
          <span className="kind-on" aria-hidden="true" style={{ transform: `translateX(${on.x}px)`, width: on.w }} />
        </div>
        <button type="button" className="rail-b left" tabIndex={-1} aria-label="Back" onClick={() => slide(-1)}><Icon name="left" /></button>
        <button type="button" className="rail-b right" tabIndex={-1} aria-label="More cuisines" onClick={() => slide(1)}><Icon name="right" /></button>
      </div>
    </div>
  );
}
