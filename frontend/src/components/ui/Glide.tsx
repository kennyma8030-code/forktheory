import { Component, createRef, type ReactNode } from "react";
import { EASE, calm } from "../../lib/motion";

interface Props {
  /** Names the list's order. When it changes, what stays glides from where it was. */
  by: string;
  className?: string;
  busy?: boolean;
  children: ReactNode;
}

/**
 * A list whose rows are seen to move when it is put in another order. Each
 * row carries a data-key: one that was on screen before the change and still
 * is glides to its new place, and one that is new eases in with its own
 * animation. A class because only one can measure the page just before React
 * changes it.
 */
export class Glide extends Component<Props> {
  private list = createRef<HTMLOListElement>();

  private rows(): HTMLElement[] {
    return [...(this.list.current?.children ?? [])].filter((c): c is HTMLElement => c instanceof HTMLElement && !!c.dataset.key);
  }

  getSnapshotBeforeUpdate(prev: Props): Map<string, number> | null {
    if (prev.by === this.props.by || calm()) return null;
    const was = new Map<string, number>();
    for (const c of this.rows()) {
      const r = c.getBoundingClientRect();
      if (r.bottom > 0 && r.top < window.innerHeight) was.set(c.dataset.key as string, r.top);
    }
    return was;
  }

  componentDidUpdate(_: Props, __: unknown, was: Map<string, number> | null): void {
    if (!was?.size) return;
    for (const c of this.rows()) {
      const top = was.get(c.dataset.key as string);
      if (top === undefined) continue;
      const by = top - c.getBoundingClientRect().top;
      if (by) c.animate([{ transform: `translateY(${by}px)` }, { transform: "none" }], { duration: 420, easing: EASE });
    }
  }

  render() {
    const { className, busy, children } = this.props;
    return <ol className={[className, busy ? "busy" : ""].filter(Boolean).join(" ")} ref={this.list} aria-busy={busy || undefined}>{children}</ol>;
  }
}
