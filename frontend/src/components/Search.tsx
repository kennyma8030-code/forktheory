import { useEffect, useId, useMemo, useRef, useState } from "react";
import { whereLine } from "../lib/format";
import { loadNames, search, suggest, type Entry, type NameHit } from "../lib/search";
import { Icon } from "./Icon";
import "./Search.css";

/** A city the box searches. */
export interface Scope {
  subreddit: string;
  name: string;
  short: string;
}

interface Props {
  /** The cities searched, in order: a bare Enter goes to the first. */
  scopes: Scope[];
  /** Only one is left; to go with the word in home/Home.tsx. */
  label: string;
  /** Example searches that take turns in it while it is empty. */
  hints: string[];
  onPlace: (subreddit: string, key: string) => void;
  onSearch: (subreddit: string, query: string) => void;
  /** Sends the text to Ask instead (components/ask). Without it the box
   *  only searches and shows no switch. */
  onAsk?: (subreddit: string, question: string) => void;
}

/** What Enter does with free text: search the names and comments, or ask. */
type Mode = "search" | "ask";

const ASK_PLACEHOLDER = "Ask what people say, like where to celebrate";

type Option =
  | { kind: "place"; scope: Scope; hit: NameHit }
  | { kind: "query"; scope: Scope };

const MAX_HITS = 6;

/**
 * The landing page's one box for both kinds of search. Names are matched as
 * you type, in the browser (lib/search.ts), and listed under the box.
 * Anything else is a question for a city's comments: Enter on free text
 * opens the city on the places that answer it (/api/search/query). Inside a
 * city the search is the palette's (search/SearchBar.tsx).
 *
 * Enter takes the highlighted row when the arrow keys have picked one, a
 * place when the text is exactly its name, and the search otherwise, so
 * "Katz's Delicatessen" opens Katz's and "date night" lists places for one.
 *
 * With onAsk the box has a second mode, chosen by the reader with the
 * switch on the box and never guessed: Ask sends the text as a question to
 * be answered from a city's comments. In that mode nothing is matched as
 * you type, since a question names no one place; across several cities the
 * list offers which city to ask.
 */
export function Search({ scopes, label, hints, onPlace, onSearch, onAsk }: Props) {
  const id = useId();
  const [mode, setMode] = useState<Mode>("search");
  // Ask can be switched off after the page has loaded with it on.
  const asking = mode === "ask" && onAsk !== undefined;
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [names, setNames] = useState<Record<string, Entry[]>>({});
  const [failed, setFailed] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const cities = scopes.map((s) => s.subreddit).join(",");

  // Names are fetched when the box is first used, not with the page: the
  // first city on focus, the rest once there is something to look up.
  const want = (subs: string[]) => {
    for (const sub of subs) {
      if (names[sub]) continue;
      loadNames(sub).then(
        (entries) => setNames((n) => (n[sub] ? n : { ...n, [sub]: entries })),
        () => setFailed(true),
      );
    }
  };

  // Another set of cities is another search: nothing typed for the last one carries over.
  useEffect(() => {
    setQ("");
    setOpen(false);
    setActive(-1);
  }, [cities]);

  const text = q.trim();
  const { options, guessed } = useMemo(() => {
    if (!text) return { options: [] as Option[], guessed: false };
    // A question goes to a city, not to a name: one city needs no list.
    if (asking) {
      return { options: scopes.length > 1 ? scopes.map((scope) => ({ kind: "query" as const, scope })) : [], guessed: false };
    }
    const loaded = scopes.filter((s) => names[s.subreddit]);
    const found = loaded.flatMap((scope) =>
      search(names[scope.subreddit], text, MAX_HITS).map((hit) => ({ kind: "place" as const, scope, hit })));
    let places = found.sort((a, b) => b.hit.score - a.hit.score).slice(0, MAX_HITS);
    let guessed = false;
    // Nothing matched in any city: offer the nearest spellings instead.
    if (!places.length && loaded.length === scopes.length) {
      places = loaded.flatMap((scope) =>
        suggest(names[scope.subreddit], text, 3).map((hit) => ({ kind: "place" as const, scope, hit })))
        .sort((a, b) => b.hit.score - a.hit.score).slice(0, 3);
      guessed = places.length > 0;
    }
    const queries = scopes.map((scope) => ({ kind: "query" as const, scope }));
    return { options: [...places, ...queries] as Option[], guessed };
  }, [text, names, scopes, asking]);

  const places = options.filter((o): o is Extract<Option, { kind: "place" }> => o.kind === "place");
  const queries = options.filter((o): o is Extract<Option, { kind: "query" }> => o.kind === "query");
  const many = scopes.length > 1;

  const choose = (o: Option) => {
    setQ("");
    setOpen(false);
    setActive(-1);
    input.current?.blur();
    if (o.kind === "place") onPlace(o.scope.subreddit, o.hit.key);
    else if (asking && onAsk) onAsk(o.scope.subreddit, text);
    else onSearch(o.scope.subreddit, text);
  };

  const submit = () => {
    if (!text) return;
    if (active >= 0 && options[active]) return choose(options[active]);
    if (asking) return choose({ kind: "query", scope: scopes[0] });
    const exact = guessed ? undefined : places.find((p) => p.hit.exact);
    choose(exact ?? { kind: "query", scope: scopes[0] });
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!options.length) return;
      e.preventDefault();
      setOpen(true);
      const step = e.key === "ArrowDown" ? 1 : -1;
      // -1 is the text itself, between the last row and the first.
      setActive((a) => ((a + 1 + step + options.length + 1) % (options.length + 1)) - 1);
    } else if (e.key === "Enter") {
      e.preventDefault();
      submit();
    } else if (e.key === "Escape" && (open || q)) {
      // Used here, so it does not also close the restaurant behind the box.
      e.preventDefault();
      if (open && text) setOpen(false);
      else setQ("");
      setActive(-1);
    }
  };

  const showList = open && text !== "" && (!asking || options.length > 0);
  const flipMode = (m: Mode) => {
    setMode(m);
    setActive(-1);
    input.current?.focus();
  };
  const optionId = (i: number) => `${id}-o${i}`;
  const sub = (o: Extract<Option, { kind: "place" }>) =>
    [whereLine(o.hit.cuisine, many ? o.scope.name : o.hit.borough), o.hit.closed ? "closed" : null].filter(Boolean).join(", ");

  return (
    <div
      className={onAsk ? "search has-mode" : "search"}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOpen(false);
      }}
    >
      <label className="sr" htmlFor={id}>{asking ? "Ask a question about restaurants" : label}</label>
      <Icon name="search" size={22} className="search-glass" />
      <input
        id={id} ref={input} type="search" autoComplete="off" spellCheck={false} enterKeyHint="search"
        role="combobox" aria-expanded={showList} aria-controls={`${id}-list`} aria-autocomplete="list"
        aria-activedescendant={showList && active >= 0 ? optionId(active) : undefined}
        placeholder={asking ? ASK_PLACEHOLDER : undefined}
        value={q}
        onFocus={() => {
          want([scopes[0].subreddit]);
          setOpen(true);
        }}
        onChange={(e) => {
          setQ(e.target.value);
          setOpen(true);
          setActive(-1);
          want(scopes.map((s) => s.subreddit));
        }}
        onKeyDown={onKey}
      />
      {q === "" && !asking && (
        <div className="search-hints" aria-hidden="true">
          <div className="search-rot">
            {[...hints, hints[0]].map((h, i) => <div key={i}>{h}</div>)}
          </div>
        </div>
      )}
      <button type="button" className="search-go" aria-label={asking ? "Ask" : "Search"} onClick={submit}>
        <Icon name="arrow" size={20} stroke={2.4} />
      </button>
      {onAsk && (
        // Two words, the one in force filled: the reader picks what Enter
        // does, and can see which it is before pressing it.
        <div className="search-mode" role="group" aria-label="What the box does">
          <button type="button" aria-pressed={!asking} onClick={() => flipMode("search")}>Search</button>
          <button type="button" aria-pressed={asking} onClick={() => flipMode("ask")}>Ask</button>
        </div>
      )}

      {showList && (
        <div className="search-list pop" id={`${id}-list`} role="listbox" aria-label="Suggestions">
          {guessed && <p className="search-note">No exact match. Did you mean</p>}
          {places.map((o, i) => (
            <button
              key={`${o.scope.subreddit}|${o.hit.key}`} type="button" role="option" id={optionId(i)}
              aria-selected={i === active} className="search-opt" tabIndex={-1}
              onMouseDown={(e) => e.preventDefault()} onMouseEnter={() => setActive(i)} onClick={() => choose(o)}
            >
              <span className="search-name">{o.hit.name}</span>
              <span className="search-sub">{sub(o)}</span>
              <span className="search-n">{o.hit.mentions.toLocaleString()} {o.hit.mentions === 1 ? "mention" : "mentions"}</span>
            </button>
          ))}
          {!asking && !places.length && !failed && Object.keys(names).length < scopes.length && <p className="search-note">Looking up names…</p>}
          {!asking && failed && <p className="search-note">Names could not be loaded.</p>}
          {many ? (
            <div className="search-topics">
              <p className="search-note">{asking ? "Ask people in" : `Places people bring up for “${text}” in`}</p>
              <div className="search-cities">
                {queries.map((o, j) => {
                  const i = places.length + j;
                  return (
                    <button
                      key={o.scope.subreddit} type="button" role="option" id={optionId(i)} aria-selected={i === active}
                      className="search-city" tabIndex={-1}
                      onMouseDown={(e) => e.preventDefault()} onMouseEnter={() => setActive(i)} onClick={() => choose(o)}
                    >
                      {o.scope.name}
                    </button>
                  );
                })}
              </div>
            </div>
          ) : (
            <button
              type="button" role="option" id={optionId(places.length)} aria-selected={places.length === active}
              className="search-opt topic" tabIndex={-1}
              onMouseDown={(e) => e.preventDefault()} onMouseEnter={() => setActive(places.length)} onClick={() => choose(queries[0])}
            >
              <span className="search-name">Places people bring up for “{text}”</span>
              <Icon name="arrow" size={16} className="search-n" />
            </button>
          )}
        </div>
      )}
    </div>
  );
}
