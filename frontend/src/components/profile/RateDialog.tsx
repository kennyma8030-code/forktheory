import { useEffect, useId, useRef, useState } from "react";
import type { MyPlaceIn, RatedKey } from "../../api/types";
import { NOTE_MAX, PARTS, dayShort, isoDay, levelLabel, withVisit } from "../../lib/mine";
import { Icon } from "../Icon";
import { Scroller } from "../ui/Scroller";
import { DayPicker } from "./DayPicker";
import { DotPick, Faces } from "./Levels";

interface Props {
  /** What is known of the visit so far. */
  was: Pick<MyPlaceIn, "visited_on" | "ratings" | "note">;
  /** Keeps what was said. Resolves to why it could not be, or null. */
  onSave: (visit: MyPlaceIn) => Promise<string | null>;
  /** Called once the dialog has been seen to go. */
  onClose: (saved: boolean) => void;
}

/** How long the dialog takes to go: ui/RatePop.css times its closing to this. */
const CLOSE_MS = 180;
/** The note says how much room is left only once it is running out. */
const NOTE_WARN = 100;
const ASK = "How was your experience?";

/**
 * How a visit was, in full. One answer is needed, the experience as a whole,
 * since a visit with nothing said of it tells the reader nothing later. The
 * five things the subreddit's rating is split into, the day and a note are
 * there to add and can each be left alone.
 *
 * It is the browser's own dialog, which keeps the focus inside and closes on
 * Escape. It stays until the API has taken what was said, because a note is
 * the reader's own writing, and one that could not be saved must not go with
 * the box it was typed in.
 */
export function RateDialog({ was, onSave, onClose }: Props) {
  const box = useRef<HTMLDialogElement>(null);
  const askId = useId();
  const [ratings, setRatings] = useState(was.ratings);
  const [day, setDay] = useState(was.visited_on);
  const [note, setNote] = useState(was.note ?? "");
  const [dating, setDating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [closing, setClosing] = useState(false);
  const today = isoDay(new Date());

  useEffect(() => {
    // Not twice: a dialog that is already open refuses to be opened again.
    if (box.current && !box.current.open) box.current.showModal();
  }, []);

  const finish = (saved: boolean) => {
    if (closing) return;
    setClosing(true);
    window.setTimeout(() => {
      // Closed before it is taken down, so that the page under it can have the focus back.
      box.current?.close();
      onClose(saved);
    }, CLOSE_MS);
  };
  const save = async () => {
    setBusy(true);
    setFailed(null);
    const refused = await onSave(withVisit(ratings, note, day));
    setBusy(false);
    if (refused === null) finish(true);
    else setFailed(refused);
  };
  // A lesser answer is taken back by choosing it again; the main one can only be changed.
  const pick = (key: RatedKey, level: number) => setRatings((r) => ({ ...r, [key]: r[key] === level ? null : level }));

  return (
    <dialog
      ref={box} className="visit" data-closing={closing} aria-labelledby={askId}
      // Escape, which would otherwise shut it at once.
      onCancel={(e) => {
        e.preventDefault();
        finish(false);
      }}
      // The browser may shut it all the same when Escape is pressed again.
      onClose={() => !closing && onClose(false)}
      // A press on the dialog itself is one on the dark around it: everything
      // inside is the form. It does not throw away words just written.
      onPointerDown={(e) => e.target === box.current && note === (was.note ?? "") && finish(false)}
    >
      <Scroller className="visit-s">
        <form
          className="visit-in"
          onSubmit={(e) => {
            e.preventDefault();
            if (ratings.overall != null && !busy) void save();
          }}
        >
          <h2 id={askId}>{ASK}</h2>
          <Faces label={ASK} level={ratings.overall} size={28} onPick={(overall) => setRatings((r) => ({ ...r, overall }))} />

          <p className="visit-opt">Optional</p>
          {PARTS.map(({ key, label }) => (
            <div key={key} className="visit-r">
              <span className="visit-k">{label}</span>
              <span className="visit-w">{levelLabel(ratings[key])}</span>
              <DotPick label={label} level={ratings[key]} onPick={(level) => pick(key, level)} />
            </div>
          ))}
          <div
            className="visit-day"
            onKeyDown={(e) => {
              // Escape puts the days away first, and the dialog after.
              if (e.key !== "Escape" || !dating) return;
              e.preventDefault();
              setDating(false);
              e.currentTarget.querySelector("button")?.focus();
            }}
          >
            <button type="button" className="visit-r" aria-expanded={dating} onClick={() => setDating((d) => !d)}>
              <span className="visit-k">Date</span>
              <span className="visit-w">{dayShort(day, new Date().getFullYear()) ?? "Not set"}</span>
              <Icon name="calendar" size={17} />
            </button>
            <div className={dating ? "fold on" : "fold"}>
              <div>
                <DayPicker
                  value={day} today={today}
                  onPick={(d) => {
                    setDay(d === day ? null : d);
                    setDating(false);
                  }}
                />
              </div>
            </div>
          </div>
          <textarea
            className="visit-note" aria-label="Note" placeholder="Add a note" rows={3} maxLength={NOTE_MAX}
            value={note} onChange={(e) => setNote(e.target.value)}
          />
          <p className="visit-left" aria-live="polite" data-shown={NOTE_MAX - note.length <= NOTE_WARN}>{NOTE_MAX - note.length} left</p>
          <div className={failed ? "fold on" : "fold"}><div>{failed && <p className="visit-no" role="alert">That was not saved: {failed}</p>}</div></div>

          <div className="visit-acts">
            <button type="button" className="btn" onClick={() => finish(false)}>Cancel</button>
            <button type="submit" className="btn solid" disabled={ratings.overall == null || busy}>{busy ? "Saving" : "Save"}</button>
          </div>
        </form>
      </Scroller>
    </dialog>
  );
}
