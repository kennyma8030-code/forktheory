import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { calm } from "../../lib/motion";

/** How much of the next word is left in sight when the row slides. */
const PEEK = 40;

interface Choice<T extends string> {
  id: T;
  label: string;
}

/** Where the chosen one lies, for what slides to it. Measured again when the
 *  row changes size: the font arrives after the first paint. */
function useUnder(chosen: string, inner: string) {
  const row = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState({ x: 0, w: 0 });
  useLayoutEffect(() => {
    const el = row.current;
    if (!el) return;
    const measure = () => {
      const on = el.querySelector<HTMLElement>(`[data-id="${chosen}"]${inner}`);
      if (on) setAt((was) => (was.x === on.offsetLeft && was.w === on.offsetWidth ? was : { x: on.offsetLeft, w: on.offsetWidth }));
    };
    measure();
    const size = new ResizeObserver(measure);
    size.observe(el);
    for (const c of el.children) size.observe(c);
    return () => size.disconnect();
  }, [chosen, inner]);
  return { row, style: { width: at.w, transform: `translateX(${at.x}px)` } };
}

interface TabsProps<T extends string> {
  tabs: readonly Choice<T>[];
  value: T;
  onChange: (id: T) => void;
  label: string;
}

/** Tabs, with a line that slides under the chosen word. */
export function Tabs<T extends string>({ tabs, value, onChange, label }: TabsProps<T>) {
  const { row, style } = useUnder(value, " span");
  // On a phone there can be more of them than fit, and then the row slides.
  useEffect(() => {
    const el = row.current, on = el?.querySelector<HTMLElement>(`[data-id="${value}"]`);
    if (!el || !on || el.scrollWidth <= el.clientWidth) return;
    const left = Math.min(el.scrollLeft, on.offsetLeft - PEEK), right = on.offsetLeft + on.offsetWidth + PEEK - el.clientWidth;
    el.scrollTo({ left: Math.max(left, right), behavior: calm() ? "auto" : "smooth" });
  }, [value, row]);
  const walk = (e: KeyboardEvent) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = tabs[(tabs.findIndex((t) => t.id === value) + step + tabs.length) % tabs.length];
    onChange(next.id);
    row.current?.querySelector<HTMLElement>(`[data-id="${next.id}"]`)?.focus();
  };
  return (
    <div className="tabs" role="tablist" aria-label={label} ref={row} onKeyDown={walk}>
      {tabs.map((t) => (
        <button key={t.id} type="button" role="tab" data-id={t.id} aria-selected={t.id === value} tabIndex={t.id === value ? 0 : -1} onClick={() => onChange(t.id)}>
          <span>{t.label}</span>
        </button>
      ))}
      <span className="tab-on" aria-hidden="true" style={style} />
    </div>
  );
}

/** Two or three words in one slot, one of them chosen. */
export function Seg<T extends string>({ tabs, value, onChange, label }: TabsProps<T>) {
  const { row, style } = useUnder(value, "");
  return (
    <div className="seg" role="group" aria-label={label} ref={row}>
      {tabs.map((t) => (
        <button key={t.id} type="button" data-id={t.id} aria-pressed={t.id === value} onClick={() => onChange(t.id)}>{t.label}</button>
      ))}
      <span className="seg-on" aria-hidden="true" style={style} />
    </div>
  );
}

/** On or off. */
export function Switch({ on, onChange, label }: { on: boolean; onChange: (on: boolean) => void; label: string }) {
  return (
    <button type="button" className="switch" role="switch" aria-checked={on} aria-label={label} onClick={() => onChange(!on)}><span /></button>
  );
}
