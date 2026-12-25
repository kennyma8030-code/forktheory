import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { IconName } from "../../lib/icons";
import { Icon } from "../Icon";
import { Scroller } from "./Scroller";

interface Props {
  /** What a screen reader calls the menu, and the button when it is only an icon. */
  label: string;
  /** What the button holds. A chevron last in it turns as the menu opens. */
  button: ReactNode;
  /** The button's class: chip, pick, or a pane's own. */
  className?: string;
  menuClass?: string;
  /** The side of the button the menu lines up with. */
  align?: "left" | "right";
  up?: boolean;
  /** Puts a box over the options that narrows them: its placeholder. The
   *  options are then handed what is typed. */
  find?: string;
  /** Where the menu hangs instead of from its button, for a button in a row
   *  that slides, whose ends would cut the menu off. It lines up with the
   *  button as it opens, and shuts if the row slides under it. Null until
   *  that element is there. */
  frame?: HTMLElement | null;
  children: (typed: string) => ReactNode;
}

/**
 * A menu of the page's own, in place of the browser's select. It stays in the
 * page while it is shut, so that it can ease both ways, and choosing an
 * Option shuts it. A click elsewhere or Escape shuts it too; the arrow keys
 * walk it.
 */
export function Dropdown({ label, button, className = "chip", menuClass = "", align = "left", up, find, frame, children }: Props) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [left, setLeft] = useState(0);
  const id = useId();
  // Drawn from the first opening on: a page of shut menus holds no options.
  const [drawn, setDrawn] = useState(false);

  const opts = () => [...(menu.current?.querySelectorAll<HTMLElement>(".dd-opt:not(:disabled)") ?? [])];
  const shut = (back = false) => {
    setOpen(false);
    if (back) root.current?.querySelector<HTMLElement>(":scope > button")?.focus({ preventScroll: true });
  };

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node) && !menu.current?.contains(e.target as Node)) setOpen(false);
    };
    // Before anything else hears it, so that it does not also close the restaurant.
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      shut(true);
    };
    const row = frame ? root.current?.closest(".rail") : null;
    const onSlide = () => setOpen(false);
    row?.addEventListener("scroll", onSlide, { passive: true });
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey, true);
    return () => {
      row?.removeEventListener("scroll", onSlide);
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open, frame]);

  const flip = () => {
    setDrawn(true);
    if (!open && frame && root.current && menu.current) {
      const at = root.current.getBoundingClientRect().left - frame.getBoundingClientRect().left;
      setLeft(Math.max(0, Math.min(at, frame.clientWidth - menu.current.offsetWidth)));
    }
    if (!open) setTyped("");
    setOpen((o) => !o);
  };
  const walk = (e: KeyboardEvent) => {
    if (e.key === "Tab" && open) return setOpen(false);
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    if (!open) flip();
    // After the paint that shows the menu: what is hidden cannot be focused.
    requestAnimationFrame(() => {
      const all = opts(), at = all.indexOf(document.activeElement as HTMLElement), step = e.key === "ArrowDown" ? 1 : -1;
      const next = at < 0 ? (step > 0 ? 0 : all.length - 1) : (at + step + all.length) % all.length;
      all[next]?.focus();
    });
  };

  const list = (
    <div
      className={["dd-menu", align === "right" ? "right" : "", up ? "up" : "", menuClass].filter(Boolean).join(" ")} id={id} ref={menu}
      data-open={open} style={frame ? { left } : undefined}
    >
      {find && (
        <label className="dd-find">
          <Icon name="search" size={15} />
          <input value={typed} placeholder={find} aria-label={find} autoComplete="off" tabIndex={open ? 0 : -1} onChange={(e) => setTyped(e.target.value)} />
        </label>
      )}
      <Scroller
        className="dd-list" role="menu" aria-label={label}
        onClick={(e) => {
          if ((e.target as Element).closest(".dd-opt")) shut(true);
        }}
      >
        {drawn && children(typed.trim().toLowerCase())}
      </Scroller>
    </div>
  );
  return (
    <div className="dd" data-open={open} ref={root} onKeyDown={walk}>
      <button type="button" className={className} aria-haspopup="menu" aria-expanded={open} aria-controls={id} aria-label={label} onClick={flip}>
        {button}
      </button>
      {frame === undefined ? list : frame && createPortal(list, frame)}
    </div>
  );
}

interface OptionProps {
  chosen?: boolean;
  icon?: IconName;
  className?: string;
  disabled?: boolean;
  onPick: () => void;
  children: ReactNode;
}

export function Option({ chosen = false, icon, className, disabled, onPick, children }: OptionProps) {
  return (
    <button
      type="button" className={className ? `dd-opt ${className}` : "dd-opt"} role="menuitemradio" aria-checked={chosen}
      disabled={disabled} onClick={onPick}
    >
      {icon && <Icon name={icon} size={17} />}
      <span>{children}</span>
      {chosen && !icon && <Icon name="check" size={15} />}
    </button>
  );
}
