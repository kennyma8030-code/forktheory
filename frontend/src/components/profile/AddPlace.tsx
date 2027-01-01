import { useEffect, useId, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import type { City } from "../../api/types";
import { cuisineKind, cuisineLabel } from "../../lib/cuisine";
import { loadNames, search, suggest, type Entry, type NameHit } from "../../lib/search";
import { useMine } from "../../state/mine";
import { Icon } from "../Icon";
import { CityName } from "../ui/CityName";
import { Dropdown, Option } from "../ui/Dropdown";
import { Facts } from "../ui/Facts";
import { Tile } from "../ui/Food";
import { Score } from "../ui/Score";

interface Props {
  /** Adds to where they have been; otherwise to the wishlist. */
  been: boolean;
  cities: City[];
  /** The city it looks in until another is chosen. */
  start: string;
  onPick: (place: NameHit, city: City) => void;
  /** Set where it adds to something other than the reader's own two lists:
   *  which places are there already, and what the field is called. */
  to?: { has: (key: string) => boolean; label: string };
}

const MOST = 6;
const plain = (c: City) => c.name.replace(/ City$/, "");

/**
 * Finds a restaurant by name and puts it on the list below, so that a reader
 * can write down where they have been without looking each place up on the
 * map. Names are matched in the browser (lib/search.ts), one city at a time.
 * One already on the list is shown and says so, but cannot be chosen; nor can
 * a visited one for the wishlist, which would drop what was said of the visit.
 */
export function AddPlace({ been, cities, start, onPick, to }: Props) {
  const id = useId();
  const { kept } = useMine();
  const [chosen, setChosen] = useState(start);
  const city = cities.find((c) => c.subreddit === chosen) ?? cities[0];
  const [typed, setTyped] = useState("");
  const [open, setOpen] = useState(false);
  const [moved, setMoved] = useState(0);
  const [names, setNames] = useState<{ city: string; entries: Entry[] } | null>(null);
  const [failed, setFailed] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);

  // Asked for when the field is first used, not with the page. A failure is
  // tried again the next time it is.
  useEffect(() => {
    if (!open) return;
    let on = true;
    setFailed(false);
    loadNames(city.subreddit).then((entries) => on && setNames({ city: city.subreddit, entries }), () => on && setFailed(true));
    return () => { on = false; };
  }, [open, city.subreddit]);

  const text = typed.trim();
  const entries = names?.city === city.subreddit ? names.entries : null;
  const listed = useMemo(() => new Map((kept[city.subreddit] ?? []).map((p) => [p.entity_key, p.status])), [kept, city.subreddit]);
  const found = useMemo(() => {
    if (!entries || !text) return null;
    const hits = search(entries, text, MOST);
    return hits.length ? { hits, guessed: false } : { hits: suggest(entries, text, 3), guessed: true };
  }, [entries, text]);
  const status = (h: NameHit) => listed.get(h.key);
  const taken = (h: NameHit) => (to ? to.has(h.key) : status(h) === "been" || (!been && status(h) === "want"));

  const showing = open && text !== "";
  // What was last found stays drawn while the menu eases away.
  const last = useRef(found);
  if (showing) last.current = found;
  const shown = last.current;
  const free = shown?.hits.filter((h) => !taken(h)) ?? [];
  const lit = free[Math.min(moved, free.length - 1)];

  const pick = (h: NameHit | undefined) => {
    if (!h || taken(h)) return;
    setTyped("");
    onPick(h, city);
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape" && typed) {
      e.preventDefault();
      setTyped("");
    } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && free.length) {
      e.preventDefault();
      setMoved((n) => (Math.min(n, free.length - 1) + (e.key === "ArrowDown" ? 1 : -1) + free.length) % free.length);
    } else if (e.key === "Enter" && !e.nativeEvent.isComposing) {
      e.preventDefault();
      if (showing && found) pick(lit);
    }
  };

  const label = to ? to.label : been ? "Add a place you have been to" : "Add a place to your wishlist";
  const average = city.averages?.overall;
  return (
    <div className="add" ref={root} onBlur={(e) => !root.current?.contains(e.relatedTarget as Node | null) && setOpen(false)}>
      <div className="add-f" onClick={(e) => e.target === e.currentTarget && input.current?.focus()}>
        <Icon name="plus" size={19} />
        <input
          ref={input} value={typed} type="text" role="combobox" aria-label={label} placeholder="Add a place" aria-expanded={showing} aria-controls={`${id}-list`} aria-autocomplete="list"
          aria-activedescendant={showing && lit ? `${id}-${lit.key}` : undefined} autoComplete="off" spellCheck={false} enterKeyHint="search" maxLength={200}
          onFocus={() => setOpen(true)} onKeyDown={onKey}
          onChange={(e) => {
            setOpen(true);
            setTyped(e.target.value);
            setMoved(0);
          }}
        />
        {cities.length > 1 && <Dropdown label={`City: ${plain(city)}`} className="pick" align="right" button={<><span>{plain(city)}</span><Icon name="down" size={14} /></>}>
          {() => cities.map((c) => (
            <Option
              key={c.subreddit} chosen={c.subreddit === city.subreddit}
              onPick={() => {
                setChosen(c.subreddit);
                setMoved(0);
                // After the menu has handed the focus back to its button.
                requestAnimationFrame(() => input.current?.focus());
              }}
            >
              <CityName c={c} plain />
            </Option>
          ))}
        </Dropdown>}
      </div>
      <div className={showing ? "add-menu on" : "add-menu"} style={(average == null ? {} : { "--avg-overall": Math.max(5, Math.min(95, average)) }) as CSSProperties}>
        {shown?.guessed && shown.hits.length > 0 && <p>Did you mean</p>}
        <div id={`${id}-list`} role="listbox" aria-label="Restaurants">
          {shown?.hits.map((h) => (
            <button
              key={h.key} id={`${id}-${h.key}`} type="button" role="option" tabIndex={-1} className="add-r" aria-selected={h === lit} aria-disabled={taken(h)}
              // Leaves the focus in the field, for the next one.
              onPointerDown={(e) => e.preventDefault()} onPointerMove={() => !taken(h) && setMoved(free.indexOf(h))} onClick={() => pick(h)}
            >
              <Tile kind={cuisineKind(h.cuisine)} size={36} />
              <span className="add-n">{h.name}</span>
              <span className="add-m"><Facts of={[h.cuisine && cuisineLabel(h.cuisine), h.hood ?? h.borough, h.closed ? "Closed" : null]} /></span>
              {to ? (taken(h) ? <span className="add-has"><Icon name="check" size={16} />Added</span> : h.pct != null && <Score pct={h.pct} />) : status(h) ? <span className="add-has"><Icon name={status(h) === "been" ? "visited" : "wishlist"} size={16} />{status(h) === "been" ? "Visited" : "Wishlist"}</span> : h.pct != null && <Score pct={h.pct} />}
            </button>
          ))}
        </div>
        {!shown && (failed ? <p role="alert">Restaurant names could not be loaded</p> : <span className="skel" aria-hidden="true" />)}
        {shown?.hits.length === 0 && <p>No restaurant by that name in {plain(city)}</p>}
      </div>
    </div>
  );
}
