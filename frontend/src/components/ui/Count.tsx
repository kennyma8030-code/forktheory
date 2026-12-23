import { useEffect, useRef } from "react";
import { calm } from "../../lib/motion";
import type { IconName } from "../../lib/icons";
import { plural } from "../../lib/format";
import { Icon } from "../Icon";

/** How many a list holds: an icon and the number, which runs to its new value
 *  when the list changes. The words are its tip and its label. */
export function Count({ n, icon = "fork", one = "restaurant", many = "restaurants" }: { n: number; icon?: IconName; one?: string; many?: string }) {
  const box = useRef<HTMLSpanElement>(null);
  const last = useRef(n);
  useEffect(() => {
    const el = box.current, from = last.current;
    last.current = n;
    if (!el) return;
    if (from === n || calm()) {
      el.textContent = n.toLocaleString();
      return;
    }
    let frame = 0;
    const start = performance.now();
    const step = (t: number) => {
      const k = Math.min(1, Math.max(0, (t - start) / 420));
      el.textContent = Math.round(from + (n - from) * (1 - (1 - k) ** 3)).toLocaleString();
      if (k < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [n]);
  const words = plural(n, one, many);
  return (
    <p className="count" data-tip={words}>
      <Icon name={icon} size={15} />
      <span ref={box} aria-hidden="true" />
      <span className="sr" role="status">{words}</span>
    </p>
  );
}
