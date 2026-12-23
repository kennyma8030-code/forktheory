import { useEffect, useRef } from "react";

/**
 * The one tooltip for the page: anything with a data-tip shows it. One element
 * moved about rather than one for each, because a list holds hundreds of
 * things with a tip. It only repeats what its control already says to a
 * screen reader, so it is hidden from one.
 */
export function Tips() {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const tip = box.current;
    if (!tip) return;
    let on: HTMLElement | null = null;
    const show = (t: HTMLElement | null) => {
      if (t === on) return;
      on = t;
      const words = t?.dataset.tip;
      if (!t || !words) return tip.classList.remove("on");
      tip.textContent = words;
      const b = t.getBoundingClientRect(), w = tip.offsetWidth, up = b.top > 48;
      const x = Math.min(window.innerWidth - w - 8, Math.max(8, b.left + b.width / 2 - w / 2));
      tip.style.transform = `translate(${Math.round(x)}px, ${Math.round(up ? b.top - tip.offsetHeight - 8 : b.bottom + 8)}px)`;
      tip.classList.add("on");
    };
    const at = (e: Event) => (e.target instanceof Element ? e.target.closest<HTMLElement>("[data-tip]") : null);
    // A finger has no hover: its press would leave the tip behind.
    const over = (e: PointerEvent) => show(e.pointerType === "mouse" ? at(e) : null);
    const focus = (e: FocusEvent) => show(e.target instanceof Element && e.target.matches(":focus-visible") ? at(e) : null);
    const hide = () => show(null);
    document.addEventListener("pointerover", over);
    document.addEventListener("focusin", focus);
    document.addEventListener("focusout", hide);
    document.addEventListener("pointerdown", hide);
    document.addEventListener("scroll", hide, true);
    return () => {
      document.removeEventListener("pointerover", over);
      document.removeEventListener("focusin", focus);
      document.removeEventListener("focusout", hide);
      document.removeEventListener("pointerdown", hide);
      document.removeEventListener("scroll", hide, true);
    };
  }, []);
  return <div className="tip" ref={box} aria-hidden="true" />;
}
