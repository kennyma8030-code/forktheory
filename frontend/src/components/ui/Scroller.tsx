import { useEffect, useRef, type HTMLAttributes, type MutableRefObject } from "react";
import { calm } from "../../lib/motion";

interface Props extends HTMLAttributes<HTMLDivElement> {
  /** The scrolling element, for a caller that scrolls it or watches it. */
  box?: MutableRefObject<HTMLDivElement | null>;
}

/**
 * A panel that scrolls, with a bar of the page's own: a rod in a slot, lying
 * in the panel's margin. The browser's takes its width from what it scrolls,
 * which pushes every card out of line with the head above it; this one takes
 * none. The panel still scrolls itself, so the wheel, the keys and touch are
 * the browser's. Its parent has to be positioned: the bar is laid over it.
 */
export function Scroller({ box, className, children, ...rest }: Props) {
  const own = useRef<HTMLDivElement | null>(null);
  const bar = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = own.current, slot = bar.current, rod = slot?.firstElementChild as HTMLElement | null;
    if (!el || !slot || !rod) return;
    let len = 0, h = 0, held: number | null = null, aimed = 0, quiet = 0, soft = 0;
    const room = () => Math.max(1, el.scrollHeight - el.clientHeight);
    const put = (y: number) => { rod.style.transform = `translateY(${y.toFixed(1)}px)`; };
    const draw = () => {
      const off = el.scrollHeight <= el.clientHeight + 1 || !el.clientHeight;
      slot.classList.toggle("off", off);
      if (off) return;
      len = Math.max(48, el.offsetHeight - 24);
      h = Math.max(40, (len * el.clientHeight) / el.scrollHeight);
      slot.style.top = `${el.offsetTop + 8}px`;
      slot.style.height = `${len}px`;
      rod.style.height = `${h}px`;
      if (held === null && !aimed) put((len - h) * Math.min(1, el.scrollTop / room()));
    };
    // The rod eases when it is what changed: a new length, or a press beside it.
    const gently = () => {
      slot.classList.add("soft");
      window.clearTimeout(soft);
      soft = window.setTimeout(() => slot.classList.remove("soft"), 340);
    };
    const ease = () => { gently(); draw(); };
    const landed = () => {
      if (!aimed) return;
      window.clearTimeout(aimed);
      aimed = 0;
      if (held === null) ease();
    };
    const onScroll = () => {
      slot.classList.add("run");
      window.clearTimeout(quiet);
      quiet = window.setTimeout(() => slot.classList.remove("run"), 700);
      draw();
    };
    const to = (e: PointerEvent, glide: boolean) => {
      const y = Math.min(len - h, Math.max(0, e.clientY - slot.getBoundingClientRect().top - (held ?? 0)));
      put(y);
      el.scrollTo({ top: (y / Math.max(1, len - h)) * room(), behavior: glide && !calm() ? "smooth" : "instant" });
    };
    const down = (e: PointerEvent) => {
      if (e.button) return;
      e.preventDefault();
      e.stopPropagation();
      slot.setPointerCapture(e.pointerId);
      slot.classList.add("held");
      const r = rod.getBoundingClientRect();
      const on = e.clientY >= r.top && e.clientY <= r.bottom;
      held = on ? e.clientY - r.top : h / 2;
      if (on) return;
      window.clearTimeout(aimed);
      aimed = window.setTimeout(landed, 1200);
      gently();
      to(e, true);
    };
    const move = (e: PointerEvent) => {
      if (held === null || (!e.movementY && aimed)) return;
      window.clearTimeout(aimed);
      aimed = 0;
      to(e, false);
    };
    const drop = () => {
      if (held === null) return;
      held = null;
      slot.classList.remove("held");
      if (!aimed) ease();
    };
    const size = new ResizeObserver(ease);
    const watch = () => {
      size.disconnect();
      size.observe(el);
      for (const c of el.children) size.observe(c);
    };
    watch();
    const kids = new MutationObserver(watch);
    kids.observe(el, { childList: true });
    el.addEventListener("scroll", onScroll, { passive: true });
    el.addEventListener("scrollend", landed);
    slot.addEventListener("pointerdown", down);
    slot.addEventListener("pointermove", move);
    slot.addEventListener("pointerup", drop);
    slot.addEventListener("pointercancel", drop);
    return () => {
      size.disconnect();
      kids.disconnect();
      [quiet, soft, aimed].forEach((t) => window.clearTimeout(t));
      el.removeEventListener("scroll", onScroll);
      el.removeEventListener("scrollend", landed);
      slot.removeEventListener("pointerdown", down);
      slot.removeEventListener("pointermove", move);
      slot.removeEventListener("pointerup", drop);
      slot.removeEventListener("pointercancel", drop);
    };
  }, []);

  return (
    <>
      <div
        {...rest} className={className ? `slides ${className}` : "slides"}
        ref={(el) => {
          own.current = el;
          if (box) box.current = el;
        }}
      >
        {children}
      </div>
      <div className="sb off" ref={bar} aria-hidden="true"><i /></div>
    </>
  );
}
