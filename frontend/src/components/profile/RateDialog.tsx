import { useEffect, useId, useRef, useState } from "react";
import type { MyRatings, RatedKey } from "../../api/types";
import { LEVELS, NOTE_MAX, NO_RATINGS, RATED, levelDots, levelLabel } from "../../lib/mine";

/** What the reader said of a visit: handed back when they save. */
export interface Said {
  ratings: MyRatings;
  note: string;
}

interface Props {
  name: string;
  /** Called once the dialog has closed: with what was said, or null if it was put aside. */
  onDone: (said: Said | null) => void;
}

/** How long the dialog takes to go: Profile.css times its closing to this. */
const CLOSE_MS = 180;
// The place as a whole is asked in full; the rest are the lesser rows under it.
const [, ...PARTS] = RATED;
/** The note says how much room is left only once it is running out. */
const NOTE_WARN = 100;

/**
 * Asked when a wishlist place is ticked as visited: how it was. One answer
 * is needed, the experience as a whole, since a visit with nothing said of it
 * tells the reader nothing later. The five things the subreddit's rating is
 * split into, and a note, are there to add and can each be left alone.
 *
 * It is the browser's own dialog, which keeps the focus inside and closes on
 * Escape. Closing waits for the dialog to be seen to go before the page is
 * told, so it eases out as it eased in.
 */
export function RateDialog({ name, onDone }: Props) {
  const box = useRef<HTMLDialogElement>(null);
  const nameId = useId();
  const askId = useId();
  const [ratings, setRatings] = useState<MyRatings>(NO_RATINGS);
  const [note, setNote] = useState("");
  const [closing, setClosing] = useState(false);

  useEffect(() => {
    // Not twice: a dialog that is already open refuses to be opened again.
    if (box.current && !box.current.open) box.current.showModal();
  }, []);

  const finish = (said: Said | null) => {
    if (closing) return;
    setClosing(true);
    window.setTimeout(() => onDone(said), CLOSE_MS);
  };
  // A lesser row is taken back by choosing it again; the main answer can only be changed.
  const pick = (key: RatedKey, level: number) =>
    setRatings((r) => ({ ...r, [key]: key !== "overall" && r[key] === level ? null : level }));

  return (
    <dialog
      ref={box} className="rate" data-closing={closing} aria-labelledby={nameId}
      // Escape, which would otherwise shut it at once.
      onCancel={(e) => {
        e.preventDefault();
        finish(null);
      }}
      // A press on the dialog itself is one on the dark around it: everything inside is the form.
      onClick={(e) => e.target === box.current && finish(null)}
    >
      <form
        className="rate-in"
        onSubmit={(e) => {
          e.preventDefault();
          if (ratings.overall != null) finish({ ratings, note });
        }}
      >
        <h2 className="rate-name" id={nameId}>{name}</h2>

        <p className="rate-ask" id={askId}>How was your experience?</p>
        <div className="rate-main" role="radiogroup" aria-labelledby={askId} aria-required="true">
          {LEVELS.map((l) => (
            <button
              key={l.level} type="button" role="radio" aria-checked={ratings.overall === l.level}
              className={`rate-big ${levelDots(l.level)?.tone ?? ""}`} onClick={() => pick("overall", l.level)}
            >
              {l.label}
            </button>
          ))}
        </div>

        <p className="rate-opt">Optional</p>
        {PARTS.map(({ key, label }) => {
          const level = ratings[key];
          const dots = levelDots(level);
          return (
            <div key={key} className="rate-row">
              <span className="rate-what">{label}</span>
              <span className={`rate-dots ${dots?.tone ?? ""}`} role="radiogroup" aria-label={label}>
                {LEVELS.map((l, i) => (
                  <button
                    key={l.level} type="button" role="radio" aria-checked={level === l.level} aria-label={l.label} title={l.label}
                    className={dots && i < dots.n ? "on" : undefined} onClick={() => pick(key, l.level)}
                  >
                    <span />
                  </button>
                ))}
              </span>
              <span className="rate-word">{levelLabel(level)}</span>
            </div>
          );
        })}
        <textarea
          className="rate-note" aria-label="Note" placeholder="Add a note" rows={3} maxLength={NOTE_MAX}
          value={note} onChange={(e) => setNote(e.target.value)}
        />
        <p className="rate-left" aria-live="polite" data-shown={NOTE_MAX - note.length <= NOTE_WARN}>{NOTE_MAX - note.length} left</p>

        <div className="rate-acts">
          <button type="button" className="profile-btn" onClick={() => finish(null)}>Cancel</button>
          <button type="submit" className="profile-btn solid" disabled={ratings.overall == null}>Save</button>
        </div>
      </form>
    </dialog>
  );
}
