import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { EASE, calm } from "../../lib/motion";

/** Who said it and when, at a comment's top: the name on the left, the date on the right. */
export function CommentHead({ author, iso, when }: { author: string | null; iso: string | null; when: string }) {
  return (
    <p className="cmt-h">
      {author && <span className={author === "[deleted]" ? "cmt-who off" : "cmt-who"}>{author === "[deleted]" ? "Deleted account" : author}</span>}
      {iso && <time dateTime={iso}>{when}</time>}
    </p>
  );
}

const GROW_MS = 300;
/** Between the words and the button after them; the first leaves room for the browser's "…". */
const AFTER_CUT = 20, AFTER_END = 8;

interface Props {
  /** The text, told whether all of it is showing. */
  children: (whole: boolean) => ReactNode;
  /** Names the text, so that another is measured afresh. */
  of: string;
  /** Its start is left out while it is cut, so there is more however short the rest. */
  ahead?: boolean;
}

/**
 * A comment's text, cut to a few lines, with More where the words stop and
 * Less where they end. The last line's end is measured, because it can be
 * anywhere across the card: where the words reach the button's place they
 * fade out under it while cut, and it takes a line of its own when whole.
 */
export function CommentText({ children, of, ahead = false }: Props) {
  const [whole, setWhole] = useState(false);
  const [long, setLong] = useState(false);
  const [at, setAt] = useState({ x: 0, tight: false });
  const text = useRef<HTMLParagraphElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  // How tall the cut text was, for the whole of it to grow from and go back to.
  const short = useRef(0);

  const measure = useCallback(() => {
    const el = text.current;
    // Nothing to measure on a tab that is not showing.
    if (!el?.clientHeight) return;
    if (!whole) setLong(ahead || el.scrollHeight > el.clientHeight + 4);
    if (!button.current) return;
    const box = el.getBoundingClientRect(), range = document.createRange();
    range.selectNodeContents(el);
    // A cut text's hidden lines are still laid out, under the ones that show.
    const seen = [...range.getClientRects()].filter((r) => r.width > 0 && r.top < box.top + el.clientHeight - 6 && r.bottom <= box.top + el.clientHeight + 6);
    const low = Math.max(...seen.map((r) => r.bottom));
    const end = Math.max(...seen.filter((r) => r.bottom > low - 8).map((r) => r.right)) - box.left;
    const room = el.clientWidth - button.current.offsetWidth;
    const x = Math.round(end + (whole ? AFTER_END : AFTER_CUT)), tight = !(x <= room);
    const next = { x: tight ? (whole ? 0 : room) : x, tight };
    setAt((was) => (was.x === next.x && was.tight === next.tight ? was : next));
  }, [whole, ahead]);

  useLayoutEffect(measure, [measure, long, of]);
  useEffect(() => {
    const el = text.current;
    if (!el) return;
    const size = new ResizeObserver(measure);
    size.observe(el);
    return () => size.disconnect();
  }, [measure]);

  const glide = (el: HTMLElement, a: number, b: number) =>
    el.animate([{ height: `${a}px`, overflow: "hidden" }, { height: `${b}px`, overflow: "hidden" }], { duration: GROW_MS, easing: EASE });
  useLayoutEffect(() => {
    const el = text.current;
    if (el && whole && short.current && !calm()) glide(el, short.current, el.offsetHeight);
  }, [whole]);
  const flip = () => {
    const el = text.current;
    if (!el) return;
    if (!whole) {
      short.current = el.offsetHeight;
      setWhole(true);
    } else if (calm()) setWhole(false);
    else glide(el, el.offsetHeight, short.current).onfinish = () => setWhole(false);
  };

  return (
    <div className="cmt-t">
      <p className={["cmt-b", whole ? "" : "cut", long && at.tight ? (whole ? "under" : "fades") : ""].filter(Boolean).join(" ")} ref={text}>{children(whole)}</p>
      {long && (
        <button type="button" className="cmt-more" aria-expanded={whole} ref={button} style={{ transform: `translateX(${at.x}px)` }} onClick={flip}>{whole ? "Less" : "More"}</button>
      )}
    </div>
  );
}
