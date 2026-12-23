import { useState, type MutableRefObject, type ReactNode } from "react";
import { Scroller } from "./Scroller";

interface Props {
  className?: string;
  label: string;
  /** What stands still over the list: the title and what narrows it. */
  head: ReactNode;
  /** What stands still under it. */
  foot?: ReactNode;
  /** The class of what scrolls, besides its own. */
  scrollClass?: string;
  box?: MutableRefObject<HTMLDivElement | null>;
  children: ReactNode;
}

/** What the city's column holds, whichever page it is on: a head that stays,
 *  and a list that scrolls under it, parted by a line once it has. */
export function Pane({ className, label, head, foot, scrollClass, box, children }: Props) {
  const [lift, setLift] = useState(false);
  return (
    <section className={className ? `pane ${className}` : "pane"} aria-label={label}>
      <header className={lift ? "head lift" : "head"}>{head}</header>
      <Scroller className={scrollClass ? `scroll ${scrollClass}` : "scroll"} box={box} onScroll={(e) => setLift(e.currentTarget.scrollTop > 4)}>{children}</Scroller>
      {foot}
    </section>
  );
}
