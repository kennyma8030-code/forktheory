import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from "react";
import type { City, CollectionPlace } from "../../api/types";
import { useReveal } from "../../hooks/useReveal";
import { ABOUT_MAX, NAME_MAX, PLACES_MAX } from "../../lib/collections";
import { cuisineLabel } from "../../lib/cuisine";
import { change, changePlaces, drop, keepIt, type Opened } from "../../state/collections";
import { signInHref, useMine } from "../../state/mine";
import type { Route } from "../../state/route";
import { CardSkeletons } from "../city/PlaceCard";
import { Icon } from "../Icon";
import { AddPlace } from "../profile/AddPlace";
import { Glide } from "../ui/Glide";
import { Pane } from "../ui/Pane";
import { Plate } from "../ui/Plate";
import { Saves } from "../ui/Saves";
import { Score } from "../ui/Score";
import { toast } from "../ui/Toast";
import { leave } from "./leave";
import { Share } from "./Share";

/** A line of the owner's own words, changed where it stands and as tall as it
 *  needs to be: a copy of the words holds the field open. */
function Words({ className, value, label, placeholder, max, autoFocus, onChange }: {
  className: string; value: string; label: string; placeholder: string; max: number; autoFocus?: boolean; onChange: (words: string) => void;
}) {
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (autoFocus) field.current?.focus({ preventScroll: true });
  }, []);
  return (
    <span className={`words ${className}`} data-words={`${value || placeholder} `}>
      <textarea
        ref={field} value={value} rows={1} maxLength={max} aria-label={label} placeholder={placeholder} autoComplete="off"
        onChange={(e) => onChange(e.target.value.replace(/\n/g, " "))}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
          e.preventDefault();
          e.currentTarget.blur();
        }}
      />
    </span>
  );
}

/** What the owner says of a restaurant, or the way to say it. */
function Note({ of, note, onSave }: { of: string; note: string; onSave: (note: string) => void }) {
  const [open, setOpen] = useState(false), [words, setWords] = useState(note);
  const area = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const a = open ? area.current : null;
    a?.focus({ preventScroll: true });
    a?.setSelectionRange(a.value.length, a.value.length);
  }, [open]);
  const done = () => {
    if (words.trim() !== note) onSave(words.trim());
    setOpen(false);
  };
  if (!open) {
    return (
      <button type="button" className={note ? "own-b" : "own-b none"} aria-label={`${note ? "Change" : "Add"} your note on ${of}`} onClick={() => { setWords(note); setOpen(true); }}>
        <span>{note || "Add a note"}</span><Icon name="edit" size={14} />
      </button>
    );
  }
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      done();
    } else if (e.key === "Escape") setOpen(false);
  };
  return (
    <span className="own-e">
      <textarea ref={area} value={words} rows={2} maxLength={200} aria-label={`Your note on ${of}`} placeholder="Why it is here, or what to order" onChange={(e) => setWords(e.target.value.replace(/\n/g, " "))} onKeyDown={onKey} />
      <span className="own-a"><button type="button" className="btn solid" onClick={done}>Done</button></span>
    </span>
  );
}

interface KeptProps {
  p: CollectionPlace;
  turn: number;
  open: boolean;
  hot: boolean;
  note: ReactNode;
  onOpen: (key: string) => void;
  onHot: (key: string | null) => void;
  /** Takes it out, where the collection is the reader's. */
  onRemove?: () => void;
}

/** A restaurant in a collection: city/PlaceCard.tsx with what it is and where
 *  as a caption to its name, and the reader's two marks beside the note, in
 *  the corner, in place of a foot. */
function Kept({ p, turn, open, hot, note, onOpen, onHot, onRemove }: KeptProps) {
  const li = useRef<HTMLLIElement>(null), key = p.entity_key;
  const facts = p.on_board ? [p.cuisine && cuisineLabel(p.cuisine), p.neighborhood].filter(Boolean) : ["No longer on the list"];
  return (
    <li
      ref={li} data-key={key} className={`card in-c${open ? " open" : ""}${hot ? " hot" : ""}${p.on_board ? "" : " gone"}`} style={{ "--i": turn } as CSSProperties}
      onPointerEnter={(e) => e.pointerType === "mouse" && onHot(key)} onPointerLeave={(e) => e.pointerType === "mouse" && onHot(null)}
    >
      {p.on_board && (
        <button
          type="button" className="card-go" aria-label={p.name} aria-current={open || undefined} onClick={() => onOpen(key)}
          onFocus={(e) => e.currentTarget.matches(":focus-visible") && onHot(key)} onBlur={() => onHot(null)}
        />
      )}
      <div className="card-head">
        <div className="name-l">
          <h2 className="name">{p.name}</h2>
          {onRemove && <button type="button" className="icon-btn own-x" aria-label={`Remove ${p.name} from this collection`} data-tip="Remove" onClick={() => leave(li.current, onRemove)}><Icon name="trash" size={15} /></button>}
        </div>
        <Score big pct={p.pct} />
      </div>
      {facts.length > 0 && <p className="in-f">{facts.map((f) => <span key={f}>{f}</span>)}</p>}
      <div className="why-l"><div className="why">{note}</div>{p.on_board && <Saves place={p} />}</div>
    </li>
  );
}

interface Props {
  opened: Opened & { retry: () => void };
  cities: City[] | null;
  /** The city the page is in: a new collection starts there. */
  city: string;
  go: (patch: Partial<Route>) => void;
  /** The reader is about to type, and a phone's keys want the room. */
  onTyping: () => void;
  hot: string | null;
  onHot: (key: string | null) => void;
  selected: string | null;
  onOpen: (key: string) => void;
}

/**
 * One collection, in the ranking's place, with its restaurants on the map.
 * Whoever has the link sees the same page; its owner can change everything on
 * it where it stands, and anyone else can save it among their own.
 */
export function One({ opened, cities, city, go, onTyping, hot, onHot, selected, onOpen }: Props) {
  const { c, is, retry } = opened;
  const me = useMine().me, signedIn = Boolean(me?.email);
  const box = useRef<HTMLDivElement | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  useReveal(box, added ?? selected);
  useEffect(() => setAdded(null), [selected]);

  const all = () => go({ page: "collections", place: null });
  const own = c?.own ?? false, places = c?.places ?? [];
  const back = signedIn && <button type="button" className="icon-btn one-back" aria-label="Back to collections" onClick={all}><Icon name="left" size={20} /></button>;
  return (
    <Pane
      className="p-one" box={box} label={c?.name || "Collection"}
      head={
        <div className="one-top">
          {back}
          {c && own ? (
            <Words className="one-n" value={c.name} label="The collection's name" placeholder="Name this collection" max={NAME_MAX} autoFocus={!c.name && !places.length} onChange={(name) => change(c.id, { name }, true)} />
          ) : <h1 className="one-n">{c ? c.name || "Untitled" : ""}</h1>}
          {c && (
            <span className="head-end">
              {own ? (
                <>
                  <button type="button" className="icon-btn" aria-label="Delete this collection" data-tip="Delete" onClick={() => { all(); drop(c.id); }}><Icon name="trash" size={17} /></button>
                  {places.length > 0 && <Share c={c} className="one-s" />}
                </>
              ) : c.saved ? (
                <>
                  <button type="button" className="icon-btn" aria-label="Remove from your collections" data-tip="Remove" onClick={() => drop(c.id)}><Icon name="trash" size={17} /></button>
                  <Share c={c} className="one-s" />
                </>
              ) : signedIn ? <button type="button" className="btn accent" onClick={() => keepIt(c)}>Save</button>
                : me?.sign_in && <a className="btn accent" href={signInHref()}>Sign in to save</a>}
            </span>
          )}
        </div>
      }
    >
      {!c ? (
        is === "gone" ? (
          <div className="empty"><Plate /><h2>This collection is not here any more</h2>{signedIn && <button type="button" className="btn" onClick={all}>Your collections</button>}</div>
        ) : is === "failed" ? (
          <div className="empty" role="alert"><h2>This collection could not be loaded</h2><button type="button" className="btn" onClick={retry}><Icon name="refresh" />Try again</button></div>
        ) : <ol className="cards"><CardSkeletons n={4} /></ol>
      ) : (
        <>
          <div className="one-h">
            {own ? <Words className="one-t" value={c.about} label="What it is for" placeholder="Say what it is for" max={ABOUT_MAX} onChange={(about) => change(c.id, { about }, true)} /> : c.about && <p className="one-t">{c.about}</p>}
            {own && cities && places.length < PLACES_MAX && (
              <div onFocus={onTyping}>
                {/* The first restaurant settles which city it is of. */}
                <AddPlace
                  been={false} cities={places.length ? cities.filter((t) => t.subreddit === c.subreddit) : cities} start={city}
                  to={{ has: (key) => places.some((p) => p.entity_key === key), label: "Add a place to this collection" }}
                  onPick={(h, t) => {
                    change(c.id, { subreddit: t.subreddit, places: [...places, { entity_key: h.key, name: h.name, cuisine: h.cuisine, neighborhood: h.hood ?? null, location: null, pct: h.pct, on_board: true, note: "" }] });
                    setAdded(h.key);
                  }}
                />
              </div>
            )}
          </div>
          {places.length === 0 && <div className="empty"><Plate /><h2>{own ? "Add the first place by name" : "Nothing in it yet"}</h2></div>}
          <Glide by={places.map((p) => p.entity_key).join("|")} className="cards">
            {places.map((p, n) => (
              <Kept
                key={p.entity_key} p={p} turn={Math.min(n, 6)} open={selected === p.entity_key} hot={hot === p.entity_key} onOpen={onOpen} onHot={onHot}
                note={own ? <Note of={p.name} note={p.note} onSave={(note) => changePlaces(c.id, (now) => now.map((o) => (o.entity_key === p.entity_key ? { ...o, note } : o)))} /> : p.note}
                onRemove={own ? () => {
                  changePlaces(c.id, (now) => now.filter((o) => o.entity_key !== p.entity_key));
                  toast("trash", `${p.name} removed`, () => changePlaces(c.id, (now) => (now.some((o) => o.entity_key === p.entity_key) ? now : [...now.slice(0, n), p, ...now.slice(n)])));
                } : undefined}
              />
            ))}
          </Glide>
        </>
      )}
    </Pane>
  );
}
