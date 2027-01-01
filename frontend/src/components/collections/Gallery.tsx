import { Component, createRef, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { City, Collection } from "../../api/types";
import { ABOUT_MAX, NAME_MAX, finds, onCard } from "../../lib/collections";
import { plural } from "../../lib/format";
import { EASE, calm } from "../../lib/motion";
import { begin, change, drop, tidy, useCollections } from "../../state/collections";
import { signInHref, useMine } from "../../state/mine";
import type { Route } from "../../state/route";
import { Icon } from "../Icon";
import { CityName } from "../ui/CityName";
import { Dropdown, Option } from "../ui/Dropdown";
import { Plate } from "../ui/Plate";
import { Score } from "../ui/Score";
import { Scroller } from "../ui/Scroller";
import { leave } from "./leave";
import { Share } from "./Share";

/** ui/Glide.tsx for cards that stand in rows: one that stays is seen to move
 *  sideways as well as up. */
class Flow extends Component<{ by: string; className: string; children: ReactNode }> {
  private list = createRef<HTMLOListElement>();
  private cards = () => [...(this.list.current?.children ?? [])] as HTMLElement[];
  getSnapshotBeforeUpdate(prev: { by: string }) {
    return prev.by === this.props.by || calm() ? null : new Map(this.cards().map((c) => [c.dataset.key, c.getBoundingClientRect()]));
  }
  componentDidUpdate(_: unknown, __: unknown, was: Map<string | undefined, DOMRect> | null) {
    if (!was) return;
    for (const c of this.cards()) {
      const old = was.get(c.dataset.key), now = c.getBoundingClientRect();
      if (old && (old.left !== now.left || old.top !== now.top)) {
        c.animate([{ transform: `translate(${old.left - now.left}px, ${old.top - now.top}px)` }, { transform: "none" }], { duration: 420, easing: EASE });
      }
    }
  }
  render() {
    return <ol className={this.props.className} ref={this.list}>{this.props.children}</ol>;
  }
}

interface CardProps {
  c: Collection;
  /** What is being searched for. */
  typed: string;
  turn: number;
  /** The averages of its own city, which its scores are coloured against. */
  average: number | undefined;
  onOpen: (c: Collection) => void;
}

/** How many restaurants a card names. The next one is seen to fade. */
const NAMED = 3;

/**
 * A collection on the restaurant's card: its name, its first restaurants and
 * their scores, over the edges of more cards. The fourth fades out as it
 * comes to the foot, so that the list is seen to go on. Its name and what it
 * is for are changed on the card itself, which keeps its size meanwhile.
 */
function Card({ c, typed, turn, average, onOpen }: CardProps) {
  const [tall, setTall] = useState<number | null>(null), [name, setName] = useState(""), [about, setAbout] = useState("");
  const li = useRef<HTMLLIElement>(null), field = useRef<HTMLInputElement>(null), pen = useRef<HTMLButtonElement>(null);
  const editing = tall !== null, called = c.name || "Untitled";
  useEffect(() => {
    if (!editing) return;
    field.current?.focus({ preventScroll: true });
    field.current?.select();
  }, [editing]);
  const edit = () => {
    setName(c.name);
    setAbout(c.about);
    setTall(li.current?.querySelector<HTMLElement>(".coll")?.offsetHeight ?? 200);
  };
  const shut = () => {
    setTall(null);
    requestAnimationFrame(() => pen.current?.focus({ preventScroll: true }));
  };
  const done = () => {
    if (!name.trim()) return;
    change(c.id, { name: name.trim(), about: about.trim() });
    shut();
  };
  const places = onCard(c, typed), next = places[NAMED]?.place;
  return (
    <li ref={li} data-key={c.id} className="stack" style={{ "--i": turn, ...(average == null ? {} : { "--avg-overall": Math.max(5, Math.min(95, average)) }) } as CSSProperties}>
      <span aria-hidden="true" /><span aria-hidden="true" />
      {editing ? (
        <form
          className="card coll editing" style={{ height: tall }}
          onSubmit={(e) => {
            e.preventDefault();
            done();
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") shut();
            else if (e.key === "Enter" && !e.nativeEvent.isComposing && e.target instanceof HTMLTextAreaElement) {
              e.preventDefault();
              done();
            }
          }}
        >
          <div className="card-head"><input ref={field} className="name" value={name} maxLength={NAME_MAX} aria-label="The collection's name" placeholder="Name this collection" autoComplete="off" onChange={(e) => setName(e.target.value)} /></div>
          <textarea value={about} maxLength={ABOUT_MAX} aria-label="What it is for" placeholder="Say what it is for" onChange={(e) => setAbout(e.target.value.replace(/\n/g, " "))} />
          <div className="coll-b"><button type="button" className="btn" onClick={shut}>Cancel</button><button type="submit" className="btn solid" disabled={!name.trim()}>Save</button></div>
        </form>
      ) : (
        <div className="card coll">
          <button type="button" className="card-go" aria-label={called} onClick={() => onOpen(c)} />
          <div className="card-head">
            <h2 className="name">{called}</h2>
            <span className="coll-a">
              {c.own && <button ref={pen} type="button" className="icon-btn" aria-label={`Edit ${called}`} data-tip="Edit" onClick={edit}><Icon name="edit" size={16} /></button>}
              <button type="button" className="icon-btn" aria-label={`${c.own ? "Delete" : "Remove"} ${called}`} data-tip={c.own ? "Delete" : "Remove"} onClick={() => leave(li.current, () => drop(c.id))}><Icon name="trash" size={16} /></button>
            </span>
          </div>
          <ul className="coll-d">
            {places.length === 0 && <li><span>Nothing in it yet</span></li>}
            {places.slice(0, NAMED).map(({ place, hit }) => <li key={place.entity_key} className={hit ? "hit" : undefined}><span>{place.name}</span><Score pct={place.pct} /></li>)}
            {next && <li className="fade" aria-hidden="true"><span>{next.name}</span><Score pct={next.pct} /></li>}
          </ul>
          <div className="card-foot">
            <span className="cui">{c.places.length} {c.places.length === 1 ? "place" : "places"}{c.own ? "" : ", shared with you"}</span>
            {c.places.length > 0 && <Share c={c} className="coll-w" />}
          </div>
        </div>
      )}
    </li>
  );
}

const plain = (c: City) => c.name.replace(/ City$/, "");
// The city the page was last kept to, for coming back to it from a collection.
let kept = "";

/** Every collection the reader made or saved, whichever city it is in. */
export function Gallery({ cities, city, go }: { cities: City[] | null; city: string; go: (patch: Partial<Route>) => void }) {
  const me = useMine().me;
  const { list, failed, retry } = useCollections(true);
  const [typed, setTyped] = useState(""), [only, setOnly] = useState(kept);
  const field = useRef<HTMLInputElement>(null);
  // Coming back from one that was begun and given nothing.
  useEffect(tidy, []);
  const keepTo = (sub: string) => {
    kept = sub;
    setOnly(sub);
  };
  const open = (c: Collection) => go({ city: c.subreddit, collection: c.id, place: null });
  const fresh = () => {
    const at = only || city;
    go({ city: at, collection: begin(at), place: null });
  };

  const held = (cities ?? []).filter((t) => list?.some((c) => c.subreddit === t.subreddit));
  const at = held.find((t) => t.subreddit === only), said = at ? plain(at) : "All cities";
  const shown = (list ?? []).filter((c) => (!at || c.subreddit === at.subreddit) && finds(c, typed));
  const signedIn = Boolean(me?.email);
  return (
    <Scroller className="full-in">
      <div className="gal">
        {/* The side bar says it to everyone who can see it. */}
        <h1 className="sr">Collections</h1>
        {signedIn && <header className="gal-h">
          {!!list?.length && (
            <div className="add-f gal-f" onClick={(e) => e.target === e.currentTarget && field.current?.focus()}>
              <Icon name="search" size={18} />
              <input
                ref={field} value={typed} type="text" aria-label="Search your collections" placeholder="Search" autoComplete="off" spellCheck={false} enterKeyHint="search" maxLength={80}
                onChange={(e) => setTyped(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setTyped("")}
              />
              {typed && <button type="button" className="icon-btn sm" aria-label="Clear the search" onClick={() => { setTyped(""); field.current?.focus(); }}><Icon name="close" size={15} /></button>}
              <Dropdown label={`City: ${said}`} className="pick" align="right" button={<><span>{at ? `r/${at.subreddit}` : said}</span><Icon name="down" size={14} /></>}>
                {() => [<Option key="" chosen={!at} onPick={() => keepTo("")}>All cities</Option>, ...held.map((t) => <Option key={t.subreddit} chosen={t === at} onPick={() => keepTo(t.subreddit)}><CityName c={t} /></Option>)]}
              </Dropdown>
            </div>
          )}
          {list && <button type="button" className="btn accent gal-n" aria-label="New collection" data-tip="New collection" onClick={fresh}><Icon name="plus" size={20} /></button>}
        </header>}
        {!me ? null : !signedIn ? (
          <div className="empty">
            <Plate />
            <h2>{me.sign_in ? "Sign in to put places together and share them" : "There is no sign-in here"}</h2>
            {me.sign_in && <a className="btn accent" href={signInHref()}>Sign in</a>}
          </div>
        ) : !list && failed ? (
          <div className="empty" role="alert">
            <h2>Your collections could not be loaded</h2>
            <button type="button" className="btn" onClick={retry}><Icon name="refresh" />Try again</button>
          </div>
        ) : !list ? (
          <ol className="gal-l">{[0, 1, 2].map((i) => <li key={i} className="stack" aria-hidden="true" style={{ "--i": i } as CSSProperties}><div className="card ghost-card coll"><span className="skel" /><span className="skel" /><span className="skel" /></div></li>)}</ol>
        ) : !list.length ? (
          <div className="empty"><Plate /><h2>Make your first collection</h2></div>
        ) : !shown.length ? (
          <div className="empty">
            <Plate />
            <h2>Nothing matches{typed.trim() ? ` \u201c${typed.trim()}\u201d` : ""}{at ? ` in ${said}` : ""}</h2>
            <button type="button" className="btn" onClick={() => { setTyped(""); keepTo(""); }}>Show all</button>
          </div>
        ) : null}
        {list && (
          <Flow by={shown.map((c) => c.id).join("|")} className="gal-l">
            {shown.map((c, n) => <Card key={c.id} c={c} typed={typed} turn={Math.min(n, 9)} average={cities?.find((t) => t.subreddit === c.subreddit)?.averages?.overall} onOpen={open} />)}
          </Flow>
        )}
        <p className="sr" role="status">{typed && list ? plural(shown.length, "collection", "collections") : ""}</p>
      </div>
    </Scroller>
  );
}
