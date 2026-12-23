import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { dayAfter, monthAfter, monthDays, monthOf, sameDay } from "../../lib/calendar";
import { monthYear } from "../../lib/format";
import { dayShort } from "../../lib/mine";
import { Icon } from "../Icon";

interface Props {
  value: string | null;
  /** Today: a visit is not in the future. */
  today: string;
  onPick: (day: string) => void;
}

const WEEK = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"];
/** The earliest visit the API takes (app/routers/me.py EARLIEST_VISIT). */
const FIRST = "2000-01-01";

/**
 * A month of days to choose one from, in place of the browser's own picker.
 * The arrow keys walk the days and Page Up and Page Down the months, turning
 * the page as they cross it.
 */
export function DayPicker({ value, today, onPick }: Props) {
  // The day the keys are at, which is also what says the month to show.
  const [at, setAt] = useState(value ?? today);
  const grid = useRef<HTMLDivElement>(null);
  const walked = useRef(false);
  const month = monthOf(at);
  const held = (day: string) => (day > today ? today : day < FIRST ? FIRST : day);
  const turn = (by: 1 | -1) => setAt((d) => held(sameDay(d, by)));

  useEffect(() => {
    if (!walked.current) return;
    walked.current = false;
    grid.current?.querySelector<HTMLElement>('[tabindex="0"]')?.focus();
  }, [at]);

  const walk = (e: KeyboardEvent) => {
    const to = { ArrowLeft: () => dayAfter(at, -1), ArrowRight: () => dayAfter(at, 1), ArrowUp: () => dayAfter(at, -7), ArrowDown: () => dayAfter(at, 7), PageUp: () => sameDay(at, -1), PageDown: () => sameDay(at, 1) }[e.key];
    if (!to) return;
    e.preventDefault();
    walked.current = true;
    setAt(held(to()));
  };

  return (
    <div className="cal">
      <div className="cal-h">
        <button type="button" className="icon-btn sm" aria-label="Month before" disabled={month <= monthOf(FIRST)} onClick={() => turn(-1)}><Icon name="left" size={16} /></button>
        <span aria-live="polite">{monthYear(`${month}-01`)}</span>
        <button type="button" className="icon-btn sm" aria-label="Month after" disabled={monthAfter(month, 1) > monthOf(today)} onClick={() => turn(1)}><Icon name="right" size={16} /></button>
      </div>
      <div className="cal-g cal-w" aria-hidden="true">{WEEK.map((d) => <span key={d}>{d}</span>)}</div>
      {/* Keyed by its month, so that each one eases in. */}
      <div className="cal-g cal-d" key={month} ref={grid} onKeyDown={walk}>
        {monthDays(month).map((day, i) => (day === null ? <span key={i} /> : (
          <button
            key={day} type="button" aria-label={dayShort(day, 0) ?? day} aria-pressed={day === value} aria-current={day === today ? "date" : undefined}
            disabled={day > today} tabIndex={day === at ? 0 : -1} onClick={() => onPick(day)}
          >
            {Number(day.slice(8))}
          </button>
        )))}
      </div>
    </div>
  );
}
