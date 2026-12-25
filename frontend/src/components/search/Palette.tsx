import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { api } from "../../api/client";
import type { SearchVocabulary } from "../../api/types";
import { cuisineKind, cuisineLabel } from "../../lib/cuisine";
import { dishFood } from "../../lib/food";
import { capitalize } from "../../lib/format";
import type { IconName } from "../../lib/icons";
import { addRecent, loadRecent, type Recent } from "../../lib/recent";
import { loadNames, search, suggest, type Entry } from "../../lib/search";
import { matchTerms, type TermKind } from "../../lib/terms";
import { Icon } from "../Icon";
import type { Scope } from "../Search";
import { Facts } from "../ui/Facts";
import { Tile } from "../ui/Food";
import { Score } from "../ui/Score";
import { Scroller } from "../ui/Scroller";
import "./Palette.css";

interface Props {
  open: boolean;
  onClose: () => void;
  /** The city it searches. */
  scope: Scope;
  onPlace: (key: string) => void;
  onSearch: (query: string) => void;
  /** Absent while Ask is off. */
  onAsk?: (question: string) => void;
}

interface Row {
  id: string;
  mark: ReactNode;
  name: string;
  more?: (string | null | undefined)[];
  end?: ReactNode;
  pick: () => void;
}
interface Group {
  label: string;
  rows: Row[];
}

const MAX_PLACES = 5;
const MAX_TERMS = 3;
const TERM: Record<TermKind, string> = { cuisine: "Cuisine", area: "Neighborhood", dish: "Dish", tag: "" };

const store = (): Storage | null => {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
};

const Mark = ({ icon, className = "" }: { icon: IconName; className?: string }) => (
  <span className={`pal-i ${className}`}><Icon name={icon} size={18} /></span>
);

/**
 * The search, over whatever page it was called from. Names are matched in the
 * browser as they are typed (lib/search.ts), with the dishes, cuisines and
 * neighborhoods the words could be the start of. The words themselves can
 * always be looked for in what people said, or asked as a question.
 *
 * The lit row is what Enter does: the restaurant when one is named, and
 * otherwise the first thing found, or the search where nothing was. It stays
 * in the page while shut, so that it eases both ways.
 */
export function Palette({ open, onClose, scope, onPlace, onSearch, onAsk }: Props) {
  const id = useId();
  const city = scope.subreddit;
  const [typed, setTyped] = useState("");
  const [moved, setMoved] = useState<number | null>(null);
  const [names, setNames] = useState<{ city: string; entries: Entry[] } | null>(null);
  const [failed, setFailed] = useState(false);
  const [vocab, setVocab] = useState<{ city: string; words: SearchVocabulary } | null>(null);
  const [recent, setRecent] = useState<Recent[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement | null>(null);
  const box = useRef<HTMLDivElement>(null);

  // Asked for when it is first opened, not with the page.
  useEffect(() => {
    if (!open) return;
    let on = true;
    setFailed(false);
    setRecent(loadRecent(store(), city));
    loadNames(city).then((entries) => on && setNames({ city, entries }), () => on && setFailed(true));
    // Suggestions only: without them it still searches.
    api.searchVocabulary(city).then((words) => on && setVocab({ city, words }), () => {});
    return () => {
      on = false;
    };
  }, [open, city]);

  // Focus goes in with it, and back to where it was when it shuts.
  useEffect(() => {
    if (!open) return;
    const from = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null;
    setTyped("");
    setMoved(null);
    input.current?.focus({ preventScroll: true });
    return () => {
      if (from?.isConnected) from.focus({ preventScroll: true });
      else input.current?.blur();
    };
  }, [open]);

  const text = typed.trim();
  const entries = names?.city === city ? names.entries : null;
  const words = vocab?.city === city ? vocab.words : null;

  const { groups, first } = useMemo(() => {
    const keep = (r: Recent) => addRecent(store(), city, r);
    const place = (e: Pick<Entry, "key" | "name" | "cuisine" | "hood" | "borough" | "closed" | "pct">, group = "p"): Row => ({
      id: `${group}|${e.key}`, name: e.name, mark: <Tile kind={cuisineKind(e.cuisine)} size={36} />,
      more: [e.cuisine && cuisineLabel(e.cuisine), e.hood ?? e.borough, e.closed ? "Closed" : null],
      end: e.pct == null ? null : <Score pct={e.pct} />,
      pick: () => {
        keep({ kind: "place", key: e.key });
        onPlace(e.key);
      },
    });
    const look = (q: string, mark: ReactNode, more = "", group = "q"): Row => ({
      id: `${group}|${more}|${q}`, name: capitalize(q), mark, more: [more],
      pick: () => {
        keep({ kind: "search", text: q });
        onSearch(q);
      },
    });
    const out: Group[] = [];
    if (!text) {
      const by = new Map(entries?.map((e) => [e.key, e]));
      const back = recent.flatMap((r) => {
        if (r.kind === "search") return [look(r.text, <Mark icon="clock" />, "", "r")];
        const e = by.get(r.key);
        return e ? [place(e, "r")] : [];
      });
      const dishes = [...(words?.dishes ?? [])].sort((a, b) => b[1] - a[1]).slice(0, 5);
      out.push({ label: "Recent", rows: back }, { label: "Dishes people name most", rows: dishes.map(([d]) => look(d, <Tile kind={dishFood(d)} size={36} />)) });
      return { groups: out.filter((g) => g.rows.length), first: 0 };
    }
    let hits = entries ? search(entries, text, MAX_PLACES) : [];
    const guessed = entries !== null && !hits.length;
    if (guessed) hits = suggest(entries, text, 3);
    out.push({ label: guessed ? "Did you mean" : "Restaurants", rows: hits.map((h) => place(h)) });
    const terms = words ? matchTerms(words, text, MAX_TERMS) : [];
    out.push({
      label: "In the comments",
      rows: [
        look(text, <Mark icon="search" />),
        // The same words again would be the row above it.
        ...terms.filter((t) => t.label.toLowerCase() !== text.toLowerCase()).map((t) =>
          look(t.label, t.kind === "area" ? <Mark icon="pin" /> : t.kind === "tag" ? <Mark icon="search" /> : <Tile kind={t.kind === "cuisine" ? cuisineKind(t.label) : dishFood(t.label)} size={36} />, TERM[t.kind], "t")),
      ],
    });
    if (onAsk) out.push({ label: "Ask", rows: [{ id: "ask", name: capitalize(text), mark: <Mark icon="ask" className="ask" />, pick: () => onAsk(text) }] });
    const named = hits.findIndex((h) => h.exact);
    return { groups: out.filter((g) => g.rows.length), first: named >= 0 ? named : guessed ? hits.length : 0 };
  }, [text, entries, words, recent, city, onPlace, onSearch, onAsk]);

  const rows = groups.flatMap((g) => g.rows);
  const cur = rows.length ? Math.min(moved ?? first, rows.length - 1) : -1;
  const optionId = (n: number) => `${id}-o${n}`;

  // Keeps the lit row in sight while the keys walk past the edge.
  useEffect(() => {
    if (moved !== null) document.getElementById(optionId(moved))?.scrollIntoView({ block: "nearest" });
  }, [moved]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    list.current?.scrollTo({ top: 0 });
  }, [text]);

  const choose = (r: Row | undefined) => {
    if (!r) return;
    onClose();
    r.pick();
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      // Used here, so that it does not also close the restaurant behind it.
      e.preventDefault();
      onClose();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (rows.length) setMoved((cur + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length);
    } else if (e.key === "Enter" && e.target === input.current && !e.nativeEvent.isComposing) {
      e.preventDefault();
      choose(rows[cur]);
    } else if (e.key === "Tab") {
      const stops = [...(box.current?.querySelectorAll<HTMLElement>("input, button:not([tabindex='-1'])") ?? [])];
      const at = stops.indexOf(document.activeElement as HTMLElement);
      e.preventDefault();
      stops[(at + (e.shiftKey ? -1 : 1) + stops.length) % stops.length]?.focus();
    }
  };

  let n = -1;
  return (
    <div className={open ? "pal-veil on" : "pal-veil"} onPointerDown={(e) => e.target === e.currentTarget && onClose()} onKeyDown={onKey}>
      <div className="pal" role="dialog" aria-modal="true" aria-label="Search" ref={box}>
        <div className="pal-in">
          <Icon name="search" size={20} />
          <input
            ref={input} value={typed} type="text" role="combobox" aria-label="Search" aria-expanded={rows.length > 0} aria-controls={`${id}-list`} aria-autocomplete="list"
            aria-activedescendant={cur >= 0 ? optionId(cur) : undefined} placeholder={onAsk ? "A restaurant, a dish or a question" : "A restaurant or a dish"}
            autoComplete="off" spellCheck={false} enterKeyHint="search" maxLength={1000}
            onChange={(e) => {
              setTyped(e.target.value);
              setMoved(null);
            }}
          />
          <button type="button" className="pal-x" aria-label="Close" onClick={onClose}><kbd>esc</kbd><Icon name="close" size={18} /></button>
        </div>
        <Scroller className="pal-b" box={list}>
          <div id={`${id}-list`} role="listbox" aria-label="Results">
            {groups.map((g) => (
              <div key={g.label} role="group" aria-label={g.label}>
                <h3 aria-hidden="true">{g.label}</h3>
                {g.rows.map((r) => {
                  const at = ++n;
                  return (
                    <button
                      key={r.id} type="button" role="option" id={optionId(at)} aria-selected={at === cur} tabIndex={-1} className="pal-r"
                      onPointerMove={(e) => e.pointerType === "mouse" && at !== cur && setMoved(at)} onPointerDown={(e) => e.preventDefault()} onClick={() => choose(r)}
                    >
                      {r.mark}
                      <span className="pal-n">{r.name}</span>
                      <span className="pal-m">{r.more?.some(Boolean) && <Facts of={r.more} />}</span>
                      {r.end}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>
          {text && !entries && (failed
            ? <p className="pal-note" role="alert">Restaurant names could not be loaded</p>
            : <div className="pal-wait" aria-hidden="true"><span className="skel" /><span className="skel" /></div>)}
        </Scroller>
        <p className="sr" role="status">{open && text ? `${rows.length} results` : ""}</p>
      </div>
    </div>
  );
}
