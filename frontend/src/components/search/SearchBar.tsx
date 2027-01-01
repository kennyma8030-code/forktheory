import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { api } from "../../api/client";
import type { SearchVocabulary } from "../../api/types";
import { sessionStore } from "../../hooks/useAsk";
import { pastQuestions } from "../../lib/ask";
import { cuisineKind, cuisineLabel } from "../../lib/cuisine";
import { dishFood, type FoodKind } from "../../lib/food";
import { capitalize } from "../../lib/format";
import { isQuestion, namesPlace } from "../../lib/line";
import { addRecent, loadRecent, type Recent } from "../../lib/recent";
import { loadNames, search, suggest, type Entry } from "../../lib/search";
import { fold, matchTerms, type TermKind } from "../../lib/terms";
import { Icon } from "../Icon";
import type { Scope } from "../Search";
import { Facts } from "../ui/Facts";
import { Tile } from "../ui/Food";
import { Score } from "../ui/Score";
import "./SearchBar.css";

interface Props {
  /** The city it searches. */
  scope: Scope;
  /** What the list under it was searched for, "" where it was not. */
  query: string;
  /** Where an answer is open under it: not asked yet or gone wrong, on its
   *  way, or there to be followed up. */
  answer: "none" | "open" | "waiting" | "answered";
  /** In use: it has the focus. The list steps back while it does. */
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onPlace: (key: string) => void;
  onSearch: (query: string) => void;
  /** Absent while Ask is off. */
  onAsk?: (question: string) => void;
  /** Goes back to a question this tab has the answer to. */
  onPast: (question: string) => void;
  onFollow: (question: string) => void;
  onStop: () => void;
  /** Leaves the search, or the answer, for the ranking. */
  onLeave: () => void;
  /** The menu of cities, at its end. It makes way for what is being typed. */
  cities?: ReactNode;
}

interface Row {
  id: string;
  /** A picture, where it is about a thing that has one. */
  mark?: ReactNode;
  name: string;
  more?: (string | null | undefined)[];
  end?: ReactNode;
  /** A whole question, which may take two lines. */
  long?: boolean;
  pick: () => void;
}
interface Group {
  label: string;
  rows: Row[];
}

const MAX_PLACES = 4;
const MAX_TERMS = 2;
/** The longest question the server takes (app/routers/ask.py MAX_QUESTION). */
const MAX_LINE = 1000;
/** It grows with a long question up to this many lines, then scrolls. */
const MAX_ROWS = 4;
const TERM: Record<TermKind, string> = { cuisine: "Cuisine", area: "Neighborhood", dish: "Dish", tag: "" };

/** What to ask, for a reader who has nothing in mind: true of any city. */
const TRIES: { food: FoodKind; question: string }[] = [
  { food: "cake", question: "Where should I take my parents for a birthday dinner that isn't too loud?" },
  { food: "soup", question: "Where is it nice to eat dinner alone, at a counter or a bar?" },
  { food: "bar", question: "What's open late that isn't pizza?" },
  { food: "sandwich", question: "Which places are really worth waiting in line for?" },
];

const store = (): Storage | null => {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
};

/**
 * The one place to type, at the head of the city's column on every page. A
 * few words are looked for and a question is answered (lib/line.ts), and a
 * restaurant's name opens it. The lit row says in words what Enter will do,
 * and the row under it is always the other way.
 *
 * Names are matched in the browser as they are typed (lib/search.ts), with
 * the dishes, cuisines and neighborhoods the words could be the start of.
 *
 * It holds what the list under it was searched for. Over an answer it is
 * empty instead, since the question stands at the head of its answer and
 * what is typed next follows it up.
 */
export function SearchBar({ scope, query, answer, open, onOpenChange, onPlace, onSearch, onAsk, onPast, onFollow, onStop, onLeave, cities }: Props) {
  const id = useId();
  const city = scope.subreddit;
  // What is being typed; null while it says what is under it.
  const [draft, setDraft] = useState<string | null>(null);
  const [moved, setMoved] = useState<number | null>(null);
  const [names, setNames] = useState<{ city: string; entries: Entry[] } | null>(null);
  const [failed, setFailed] = useState(false);
  const [vocab, setVocab] = useState<{ city: string; words: SearchVocabulary } | null>(null);
  const [recent, setRecent] = useState<Recent[]>([]);
  const input = useRef<HTMLTextAreaElement>(null);
  const list = useRef<HTMLDivElement>(null);

  // Asked for when it is first used, not with the page.
  useEffect(() => {
    if (!open) return;
    let on = true;
    setFailed(false);
    setMoved(null);
    setRecent(loadRecent(store(), city));
    loadNames(city).then((entries) => on && setNames({ city, entries }), () => on && setFailed(true));
    // Suggestions only: without them it still searches.
    api.searchVocabulary(city).then((words) => on && setVocab({ city, words }), () => {});
    return () => {
      on = false;
    };
  }, [open, city]);

  // Another search, or none: what was being typed was for the last one.
  useEffect(() => setDraft(null), [query, city]);

  const value = draft ?? query;
  const text = draft?.trim() ?? "";
  const following = answer === "answered", waiting = answer === "waiting";
  const entries = names?.city === city ? names.entries : null;
  const words = vocab?.city === city ? vocab.words : null;

  const { groups, first } = useMemo(() => {
    const keep = (r: Recent) => addRecent(store(), city, r);
    const place = (e: Pick<Entry, "key" | "name" | "cuisine" | "hood" | "borough" | "closed" | "pct">): Row => ({
      id: `p|${e.key}`, name: e.name, mark: <Tile kind={cuisineKind(e.cuisine)} size={32} />,
      more: [e.cuisine && cuisineLabel(e.cuisine), e.hood ?? e.borough, e.closed ? "Closed" : null],
      end: e.pct == null ? null : <Score pct={e.pct} />,
      pick: () => {
        keep({ kind: "place", key: e.key });
        onPlace(e.key);
      },
    });
    const look = (q: string, row: Partial<Row>): Row => ({
      id: `q|${q}`, name: capitalize(q), ...row,
      pick: () => {
        keep({ kind: "search", text: q });
        onSearch(q);
      },
    });
    const asks = (q: string, row: Partial<Row>): Row => ({
      id: `a|${q}`, name: capitalize(q), ...row,
      pick: () => {
        keep({ kind: "ask", text: q });
        // Every answer costs, so one this tab still has is gone back to.
        if (pastQuestions(sessionStore(), city).includes(q)) onPast(q);
        else onAsk?.(q);
      },
    });
    const out: Group[] = [];
    const none = { groups: out, first: -1 };
    if (!text) {
      // Under an answer the likeliest next thing is a question of the reader's own.
      if (following || waiting) return none;
      const by = new Map(entries?.map((e) => [e.key, e]));
      const back = recent.flatMap((r): Row[] => {
        const mark = <span className="omni-i"><Icon name="clock" size={18} /></span>;
        if (r.kind === "search") return [look(r.text, { mark })];
        if (r.kind === "ask") return onAsk ? [asks(r.text, { mark, long: true })] : [];
        const e = by.get(r.key);
        return e ? [place(e)] : [];
      });
      if (back.length) out.push({ label: "Recent", rows: back });
      if (onAsk) out.push({ label: "Try", rows: TRIES.map((t) => asks(t.question, { id: `t|${t.food}`, mark: <Tile kind={t.food} size={32} />, long: true })) });
      else {
        const dishes = [...(words?.dishes ?? [])].sort((a, b) => b[1] - a[1]).slice(0, 5);
        if (dishes.length) out.push({ label: "Dishes people name most", rows: dishes.map(([d]) => look(d, { id: `d|${d}`, mark: <Tile kind={dishFood(d)} size={32} /> })) });
      }
      return none;
    }

    const terms = words ? matchTerms(words, text, MAX_TERMS) : [];
    const isTerm = terms.some((t) => fold(t.label) === fold(text));
    const question = following || isQuestion(text);
    let hits = entries ? search(entries, text, MAX_PLACES) : [];
    const guessed = entries !== null && !hits.length && !terms.length && !question;
    if (guessed) hits = suggest(entries, text, 3);
    const named = guessed ? -1 : hits.findIndex((h) => namesPlace(text, h, isTerm));

    const places = look(text, { id: "list", name: "See places" });
    const written: Row[] = !onAsk || waiting ? []
      : following ? [{ id: "answer", name: "Ask a follow-up", pick: () => onFollow(text) }]
        : [asks(text, { id: "answer", name: "Get an answer" })];
    const ways = question ? [...written, places] : [places, ...written];
    const rows = hits.map(place);
    const others = terms.filter((t) => fold(t.label) !== fold(text)).map((t) => look(t.label, {
      id: `w|${t.label}`, more: [TERM[t.kind]],
      mark: t.kind === "cuisine" || t.kind === "dish"
        ? <Tile kind={t.kind === "cuisine" ? cuisineKind(t.label) : dishFood(t.label)} size={32} />
        : <span className="omni-i"><Icon name={t.kind === "area" ? "pin" : "search"} size={18} /></span>,
    }));
    if (guessed) out.push({ label: "", rows: ways }, { label: "Did you mean", rows });
    else if (named >= 0) out.push({ label: "", rows: [rows[named], ...ways, ...rows.filter((_, i) => i !== named), ...others] });
    else out.push({ label: "", rows: [...ways, ...others, ...rows] });
    // A question typed while the last is being answered has nowhere to go
    // yet, and Enter must not throw the answer away for a list.
    return { groups: out.filter((g) => g.rows.length), first: waiting && named < 0 ? -1 : 0 };
  }, [text, entries, words, recent, city, following, waiting, onPlace, onSearch, onAsk, onPast, onFollow]);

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

  // As tall as its words. Read with the easing off, or a height still on its
  // way to the last one is taken for the height of the text.
  const fit = useCallback(() => {
    const el = input.current;
    if (!el) return;
    const was = el.style.height, line = parseFloat(getComputedStyle(el).lineHeight) || 24;
    el.style.transition = "none";
    el.style.height = `${line}px`;
    const tall = el.value ? Math.min(el.scrollHeight, line * MAX_ROWS) : line;
    el.style.height = was || `${line}px`;
    void el.offsetWidth;
    el.style.transition = "";
    el.style.height = `${tall}px`;
  }, []);
  useLayoutEffect(fit, [fit, value]);
  useEffect(() => {
    const el = input.current;
    if (!el) return;
    let width = 0;
    const size = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      fit();
    });
    size.observe(el);
    return () => size.disconnect();
  }, [fit]);

  const done = () => {
    setDraft(null);
    input.current?.blur();
  };
  const choose = (r: Row | undefined) => {
    if (!r) return;
    done();
    r.pick();
  };
  const enter = () => {
    if (rows[cur]) return choose(rows[cur]);
    // A search emptied and sent is a search ended.
    if (draft !== null && !text && query) {
      done();
      onLeave();
    }
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Escape") {
      // Used here, so that it does not also close the restaurant beside it.
      e.preventDefault();
      done();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!rows.length) return;
      e.preventDefault();
      const by = e.key === "ArrowDown" ? 1 : -1;
      setMoved(cur < 0 ? (by > 0 ? 0 : rows.length - 1) : (cur + by + rows.length) % rows.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      enter();
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    enter();
  };
  // What has been typed goes first, and only then the search or the answer.
  const leaves = !value && answer !== "none" || (draft === null && query !== "");
  const clear = () => {
    if (!leaves) {
      setDraft("");
      input.current?.focus({ preventScroll: true });
      return;
    }
    done();
    onLeave();
  };

  const short = scope.name.replace(/ City$/, "");
  const hint = following ? "Ask a follow-up" : onAsk ? `Search or ask about ${short}` : `Search ${short}`;
  // Beside the menu of cities there is no need, and no room, to name this one.
  const shown = cities && !following ? (onAsk ? "Search or ask" : "Search") : hint;
  const out = leaves ? (answer === "none" ? "Clear search" : "Close answer") : "Clear";
  let n = -1;
  return (
    <form
      className="omni" role="search" onSubmit={submit} onFocus={() => document.activeElement === input.current && onOpenChange(true)}
      onBlur={(e) => {
        if (e.currentTarget.contains(e.relatedTarget)) return;
        // Emptied and left, it says again what the list was searched for.
        if (!text) setDraft(null);
        onOpenChange(false);
      }}
    >
      <div className="omni-in" onMouseDown={(e) => {
        // Anywhere on it is the field, except its buttons.
        if (e.target instanceof Element && !e.target.closest("button, textarea, .dd")) {
          e.preventDefault();
          input.current?.focus({ preventScroll: true });
        }
      }}>
        <Icon name="search" size={20} />
        <textarea
          id="bar" ref={input} rows={1} value={value} placeholder={shown} aria-label={hint} role="combobox" aria-expanded={open && rows.length > 0} aria-controls={`${id}-list`}
          aria-autocomplete="list" aria-activedescendant={open && cur >= 0 ? optionId(cur) : undefined} aria-keyshortcuts="/"
          autoComplete="off" spellCheck={false} enterKeyHint={isQuestion(text) || following ? "send" : "search"} maxLength={MAX_LINE}
          onFocus={(e) => query && draft === null && e.currentTarget.select()} onKeyDown={onKey}
          onChange={(e) => {
            // One line of words, however it was pasted.
            setDraft(e.target.value.replace(/\s*\n\s*/g, " "));
            setMoved(null);
          }}
        />
        {(value || answer !== "none") && (
          <button type="button" className="omni-x" aria-label={out} data-tip={leaves ? out : undefined} onMouseDown={(e) => e.preventDefault()} onClick={clear}><Icon name="close" size={17} /></button>
        )}
        {waiting
          ? <button key="stop" type="button" className="send stop" aria-label="Stop" data-tip="Stop" onClick={onStop}><span /></button>
          : text && <button key="send" type="submit" className="send on" aria-label={rows[cur]?.name ?? "Search"} onMouseDown={(e) => e.preventDefault()}><Icon name="up" size={17} stroke={2.4} /></button>}
        {cities && <div className={open && text ? "omni-city away" : "omni-city"}>{cities}</div>}
      </div>
      <div className={open && (rows.length > 0 || (text && !entries)) ? "fold on" : "fold"} aria-hidden={!open || undefined}>
        <div>
          <div className="omni-b" ref={list}>
            <div id={`${id}-list`} role="listbox" aria-label="Suggestions">
              {groups.map((g) => (
                <div key={g.label} role="group" aria-label={g.label || undefined}>
                  {g.label && <h3 aria-hidden="true">{g.label}</h3>}
                  {g.rows.map((r) => {
                    const at = ++n;
                    return (
                      <button
                        key={r.id} type="button" role="option" id={optionId(at)} aria-selected={at === cur} tabIndex={-1} className={r.long ? "omni-r long" : "omni-r"}
                        onPointerMove={(e) => e.pointerType === "mouse" && at !== cur && setMoved(at)} onMouseDown={(e) => e.preventDefault()} onClick={() => choose(r)}
                      >
                        {r.mark ?? <span className="omni-i" />}
                        <span className="omni-n">{r.name}</span>
                        <span className="omni-m">{r.more?.some(Boolean) && <Facts of={r.more} />}</span>
                        {r.end}
                        <span className="omni-go" aria-hidden="true"><Icon name="enter" size={16} /></span>
                      </button>
                    );
                  })}
                </div>
              ))}
            </div>
            {text && !entries && (failed
              ? <p className="omni-note" role="alert">Restaurant names could not be loaded</p>
              : <div className="omni-wait" aria-hidden="true"><span className="skel" /></div>)}
          </div>
        </div>
      </div>
      <p className="sr" role="status">{open && text ? `${rows.length} suggestions` : ""}</p>
    </form>
  );
}
