import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent, type ReactNode } from "react";
import type { AskResponse, Mention } from "../../api/types";
import { sessionStore, type AskState } from "../../hooks/useAsk";
import { useNames, type Names } from "../../hooks/useNames";
import { useReveal } from "../../hooks/useReveal";
import { citationMention, draftText, pastQuestions, placeLabel, type Turn } from "../../lib/ask";
import { afterStop, layAnswer, looks, looksNow, unplaced, type Look, type Part } from "../../lib/askLayout";
import { citationOrder, glue, parseAnswer, resolve, type Glued, type Inline } from "../../lib/askMarkup";
import { cuisineLabel } from "../../lib/cuisine";
import type { FoodKind } from "../../lib/food";
import { capitalize } from "../../lib/format";
import { calm } from "../../lib/motion";
import { Icon } from "../Icon";
import type { Scope } from "../Search";
import { CommentCard } from "../place/Comments";
import { Dropdown, Option } from "../ui/Dropdown";
import { Facts } from "../ui/Facts";
import { Food, Tile } from "../ui/Food";
import { Pane } from "../ui/Pane";
import { Score } from "../ui/Score";
import { FlowPanel } from "./FlowPanel";
import "./Ask.css";

interface Props {
  scope: Scope;
  /** The conversation route.ask opened; no turns on a page nothing has been asked on yet. */
  ask: AskState;
  /** Whether Ask is switched on; null until the server has said. */
  enabled: boolean | null;
  /** ?dev=1: how each answer was made, in full, under its steps. */
  dev: boolean;
  /** Asks a first question: a new conversation. */
  onAsk: (question: string) => void;
  /** Leaves this conversation for an empty page. */
  onNew: () => void;
  /** Goes to a question this tab has the answer to, without asking it again. */
  onPast?: (question: string) => void;
  placeHref: (key: string) => string;
  hot: string | null;
  onHot: (key: string | null) => void;
  selected: string | null;
  onOpen: (key: string) => void;
}

/** What to ask, for a reader who has nothing in mind: true of any city. */
const TRIES: { food: FoodKind; name: string; question: string }[] = [
  { food: "cake", name: "Birthday with my parents", question: "Where should I take my parents for a birthday dinner that isn't too loud?" },
  { food: "soup", name: "Eating alone", question: "Where is it nice to eat dinner alone, at a counter or a bar?" },
  { food: "bar", name: "Late, and not pizza", question: "What's open late that isn't pizza?" },
  { food: "sandwich", name: "Worth the line", question: "Which places are really worth waiting in line for?" },
];
/** The longest question the server takes (app/routers/ask.py MAX_QUESTION). */
const MAX_QUESTION = 1000;

/**
 * Ask, in the city's column: a question, what is being looked up while it is
 * answered, and the answer, with the restaurants it is about as cards and
 * every claim's comment a press away under the words that lean on it. The
 * next question goes under the last. The conversation itself is App's
 * (hooks/useAsk.ts), so leaving for the list and coming back loses nothing.
 */
export function AskPane({ scope, ask, enabled, dev, onAsk, onNew, onPast, placeHref, hot, onHot, selected, onOpen }: Props) {
  const { turns, waiting, follow, again, stop } = ask;
  const names = useNames(scope.subreddit);
  const box = useRef<HTMLDivElement | null>(null);
  useReveal(box, selected);
  const answered = turns.some((t) => t.state === "done");

  // Only a question the reader has just sent is scrolled to, so that its
  // answer arrives in sight. Coming back to a conversation leaves it alone.
  const sent = useRef(false);
  // The pane's height when a follow-up was sent. Its turn is at least as tall,
  // or there would be nothing under it yet to scroll it up by.
  const [room, setRoom] = useState(0);
  useEffect(() => {
    if (!sent.current) return;
    sent.current = false;
    const all = box.current?.querySelectorAll<HTMLElement>(".turn"), turn = all?.[all.length - 1];
    if (!turn || !box.current) return;
    const top = turn.getBoundingClientRect().top - box.current.getBoundingClientRect().top + box.current.scrollTop;
    box.current.scrollTo({ top: turns.length > 1 ? top : 0, behavior: calm() ? "auto" : "smooth" });
  }, [turns]);
  const send = (text: string) => {
    sent.current = true;
    // A follow-up needs an answer to follow.
    if (answered) {
      setRoom(box.current?.clientHeight ?? 0);
      follow(text);
    } else onAsk(text);
  };

  const now = turns[0]?.question;
  // Read again whenever an answer lands, which is when one is added.
  const past = useMemo(() => pastQuestions(sessionStore(), scope.subreddit).filter((q) => q !== now), [scope.subreddit, now, answered]); // eslint-disable-line react-hooks/exhaustive-deps

  const head = (
    <div className="head-top">
      <h1 className="title">Ask</h1>
      <div className="ask-tools">
        {onPast && past.length > 0 && (
          <Dropdown label="Past questions" className="pick" align="right" menuClass="ask-past" button={<><Icon name="clock" size={16} /><span>Past questions</span><Icon name="down" size={14} /></>}>
            {() => past.map((q) => <Option key={q} onPick={() => onPast(q)}>{q}</Option>)}
          </Dropdown>
        )}
        {turns.length > 0 && enabled && (
          <button type="button" className="icon-btn" aria-label="New question" data-tip="New question" onClick={onNew}><Icon name="plus" size={18} /></button>
        )}
      </div>
    </div>
  );

  return (
    <Pane
      className="p-ask" label="Ask" head={head} box={box} scrollClass="talk"
      foot={enabled ? <Write waiting={waiting} placeholder={answered ? "Ask a follow-up" : `Ask about food in ${scope.name}`} onSend={send} onStop={stop} /> : undefined}
    >
      {turns.length > 0 ? turns.map((t, i) => (
        <TurnView
          key={`${now}|${i}`} turn={t} room={i > 0 && i === turns.length - 1 ? room : 0} can={enabled === true && i === turns.length - 1} off={enabled === false} dev={dev} names={names}
          placeHref={placeHref} hot={hot} onHot={onHot} selected={selected} onOpen={onOpen} onAgain={again}
        />
      )) : enabled ? (
        <ul className="tries">
          {TRIES.map((t, i) => (
            <li key={t.name} style={{ "--i": i } as CSSProperties}>
              <button type="button" className="try" onClick={() => send(t.question)}>
                <Tile kind={t.food} size={36} />
                <span><b>{t.name}</b><span>{t.question}</span></span>
              </button>
            </li>
          ))}
        </ul>
      ) : enabled === false ? <Off /> : null}
    </Pane>
  );
}

const Off = () => (
  <div className="empty">
    <Food kind="plate" size={56} />
    <h2>Ask is off right now</h2>
  </div>
);

/** The field at the foot. Its button sends, and while an answer is on its way stops it. */
function Write({ waiting, placeholder, onSend, onStop }: { waiting: boolean; placeholder: string; onSend: (text: string) => void; onStop: () => void }) {
  const [draft, setDraft] = useState("");
  const text = draft.trim();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (waiting || !text) return;
    onSend(text);
    setDraft("");
  };
  return (
    <form className="write" onSubmit={submit}>
      <label className="write-in">
        <input
          type="text" value={draft} placeholder={placeholder} aria-label={placeholder} autoComplete="off" enterKeyHint="send" maxLength={MAX_QUESTION}
          onChange={(e) => setDraft(e.target.value)}
        />
        {waiting
          ? <button key="stop" type="button" className="send stop" aria-label="Stop" data-tip="Stop" onClick={onStop}><span /></button>
          : <button key="send" type="submit" className={text ? "send on" : "send"} aria-label="Ask" disabled={!text}><Icon name="up" size={18} stroke={2.4} /></button>}
      </label>
    </form>
  );
}

interface TurnProps {
  turn: Turn;
  /** The least height it takes, in pixels. */
  room: number;
  /** It can be asked again: the last question, with Ask switched on. */
  can: boolean;
  off: boolean;
  dev: boolean;
  names: Names | null;
  placeHref: (key: string) => string;
  hot: string | null;
  onHot: (key: string | null) => void;
  selected: string | null;
  onOpen: (key: string) => void;
  onAgain: () => void;
}

function TurnView({ turn, room, can, off, dev, onAgain, ...rest }: TurnProps) {
  const waiting = turn.state === "waiting" ? turn : null;
  const reply = turn.state === "done" ? turn.reply : null;
  // A lookup is asked for by a place's key; the reader is shown its name.
  const nameOf = (key: string) => rest.names?.get(key)?.name ?? placeLabel(key);
  const draft = waiting?.progress?.text ? draftText(waiting.progress.text) : "";
  return (
    <section className="turn" aria-label={turn.question} style={room ? { minHeight: room } : undefined}>
      <h2 className="asked">{capitalize(turn.question)}</h2>
      {(waiting || reply) && (
        <Steps
          // One that failed was asked again another way, which is the dev view's business.
          looks={(waiting ? looksNow(waiting.progress, nameOf) : looks(reply?.steps ?? [], [], nameOf)).filter((l) => dev || l.state !== "failed")} started={waiting?.started}
          steps={(waiting?.progress?.steps ?? reply?.steps ?? []).filter((s) => dev || !s.error)} flow={dev && reply ? { trace: reply.trace, error: reply.trace_error } : null}
        />
      )}
      {/* The same element while it is written and once it is checked, so that
          nothing jumps when the one takes the other's place. */}
      {(draft || reply) && <Answer text={reply?.answer ?? draft} reply={reply} {...rest} dev={dev} />}
      {waiting && !draft && <div className="ans-wait" aria-hidden="true"><span className="skel" /><span className="skel" /><span className="skel" /></div>}
      {reply && can && <button type="button" className="btn re-ask" onClick={onAgain}><Icon name="refresh" size={15} />Ask again</button>}
      {turn.state === "idle" && (off
        ? <p className="turn-msg">Ask is off right now.</p>
        // Arrived at by a link or a reload. Every answer costs, so the reader asks for it.
        : can && <div className="turn-msg"><button type="button" className="btn accent" onClick={onAgain}>Ask this</button></div>)}
      {turn.state === "stopped" && (
        <div className="turn-msg"><p>Stopped</p>{can && <button type="button" className="btn" onClick={onAgain}>Ask again</button>}</div>
      )}
      {turn.state === "failed" && (
        <>
          <div className="turn-msg" role="alert">
            <p>{turn.failure.message}</p>
            {turn.failure.detail && <p className="turn-small">{turn.failure.detail}</p>}
            {can && turn.failure.retry && <button type="button" className="btn" onClick={onAgain}>Try again</button>}
          </div>
          {dev && (turn.failure.trace != null || turn.failure.trace_error) && (
            <Steps looks={[{ id: "stop", label: "Where it stopped", state: "failed" }]} steps={[]} flow={{ trace: turn.failure.trace, error: turn.failure.trace_error }} />
          )}
        </>
      )}
      <p className="sr" role="status">{waiting ? (draft ? "Writing the answer" : "Looking for an answer") : reply ? "Answered" : ""}</p>
    </section>
  );
}

/** What is being looked up, a line for each, and once pressed what each
 *  lookup found. `flow` is the dev view's whole account of the request. */
function Steps({ looks: all, steps, started, flow }: { looks: Look[]; steps: AskResponse["steps"]; started?: number; flow: { trace?: unknown; error?: string } | null }) {
  const [open, setOpen] = useState(false);
  // Drawn from the first opening on, and kept so that it can fold away.
  const [drawn, setDrawn] = useState(false);
  const secs = useSeconds(started);
  const more = steps.length > 0 || flow !== null;
  if (!all.length && !more) return null;
  return (
    <>
      <button
        type="button" className="steps" aria-expanded={more ? open : undefined} disabled={!more}
        onClick={() => {
          setDrawn(true);
          setOpen((v) => !v);
        }}
      >
        <span className="steps-l">
          {all.map((l) => (
            <span key={l.id} className={`step ${l.state}`}>
              {l.state === "now" ? <i className="step-now" /> : <Icon name={l.state === "done" ? "check" : "close"} size={13} stroke={2.6} />}
              <span>{l.label}</span>
            </span>
          ))}
          {secs !== null && secs > 2 && <span className="step-secs">{secs}s</span>}
        </span>
        {more && <Icon name="down" size={14} className="steps-go" />}
      </button>
      <div className={open ? "fold on" : "fold"}>
        <div>
          {drawn && (flow?.trace != null ? <FlowPanel trace={flow.trace} /> : (
            <ul className="found-l">
              {steps.map((s, i) => <li key={i} className={s.error ? "failed" : undefined}><Icon name={s.error ? "close" : "check"} size={13} stroke={2.6} /><span>{s.summary}</span></li>)}
              {flow && <li><span>{flow.error ?? "This answer has no flow to show: ask it again to see one."}</span></li>}
            </ul>
          ))}
        </div>
      </div>
    </>
  );
}

/** Whole seconds since `started`, while there is one. */
function useSeconds(started: number | undefined): number | null {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (started === undefined) return;
    setNow(Date.now());
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [started]);
  return started === undefined ? null : Math.max(0, Math.floor((now - started) / 1000));
}

interface AnswerProps extends Pick<TurnProps, "names" | "placeHref" | "hot" | "onHot" | "selected" | "onOpen" | "dev"> {
  text: string;
  /** The finished answer, whose comments and places the server has checked.
   *  Until then the words are drawn with no citation, since none has been. */
  reply: AskResponse | null;
}

const has = (o: object, k: string) => Object.prototype.hasOwnProperty.call(o, k);
const NO_CITATIONS: AskResponse["citations"] = {};

function Answer({ text, reply, names, placeHref, hot, onHot, selected, onOpen, dev }: AnswerProps) {
  const citations = reply?.citations ?? NO_CITATIONS;
  const place = (key: string) => {
    const said = reply && has(reply.places, key) ? reply.places[key] : null, known = names?.get(key);
    if (reply ? !said : !known) return null;
    return {
      name: said?.name ?? known?.name ?? placeLabel(key), cuisine: said?.cuisine ?? known?.cuisine ?? null,
      area: known?.hood ?? said?.borough ?? known?.borough, pct: known?.pct ?? null,
    };
  };
  const { parts, order, mentions } = useMemo(() => {
    const cited = (id: string) => has(citations, id);
    const blocks = parseAnswer(text).map((b) => (b.t === "p" ? { ...b, kids: resolve(b.kids, cited) } : { ...b, items: b.items.map((it) => resolve(it, cited)) }));
    const order = citationOrder(blocks, cited);
    return {
      parts: layAnswer(blocks, (key) => (reply ? has(reply.places, key) : names?.has(key) ?? false)), order,
      // Made once for each answer, so that a comment's memo holds.
      mentions: new Map<string, Mention>(order.map((id, n) => [id, citationMention(citations[id], n + 1)])),
    };
  }, [text, reply, citations, names]);
  const [open, setOpen] = useState<{ part: number; id: string } | null>(null);

  // A link's own click, and only an ordinary one: any other opens it elsewhere.
  const go = (key: string) => (e: React.MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onOpen(key);
  };
  const light = (key: string) => ({
    onPointerEnter: (e: React.PointerEvent) => e.pointerType === "mouse" && onHot(key),
    onPointerLeave: (e: React.PointerEvent) => e.pointerType === "mouse" && onHot(null),
  });

  const draw = (xs: Inline[], part: number, path: string, held = false): ReactNode[] => (held ? xs as Glued[] : glue(xs)).map((x, i) => {
    const k = `${path}.${i}`;
    if (x.t === "text") return <Fragment key={k}>{x.s}</Fragment>;
    if (x.t === "glue") return <span key={k} className="glue">{draw(afterStop(x.kids), part, k, true)}</span>;
    if (x.t === "bold") return <b key={k}>{draw(x.kids, part, k)}</b>;
    if (x.t === "place") {
      const p = place(x.key);
      // One the reply has no entry for keeps its words, unlinked.
      if (!p) return <Fragment key={k}>{placeLabel(x.key)}</Fragment>;
      const card = parts[part];
      if (card.t === "pick" && card.key === x.key) return <b key={k}>{p.name}</b>;
      return <a key={k} className="ans-place" href={placeHref(x.key)} onClick={go(x.key)} {...light(x.key)}>{p.name}</a>;
    }
    const m = mentions.get(x.id);
    if (!m) return null;
    const n = order.indexOf(x.id) + 1, on = open?.part === part && open.id === x.id;
    return (
      <button key={k} type="button" className="cite" aria-expanded={on} aria-label={`Comment ${n}`} onClick={() => setOpen(on ? null : { part, id: x.id })}>{n}</button>
    );
  });
  const under = (part: number) => {
    const m = open?.part === part ? mentions.get(open.id) : undefined;
    return <Cited mention={m ?? null} name={m && citations[m.comment_id]?.name} dev={dev} />;
  };

  const drawn = (p: Part, i: number) => {
    const style = { "--i": Math.min(i, 5) } as CSSProperties;
    if (p.t === "pick") {
      const at = place(p.key);
      return (
        <div key={i} className={`pick-c${selected === p.key ? " open" : ""}${hot === p.key ? " hot" : ""}`} data-key={p.key} style={style} {...light(p.key)}>
          {at && <Hit href={placeHref(p.key)} onClick={go(p.key)} place={at} current={selected === p.key} />}
          {p.kids.length > 0 && <p>{draw(p.kids, i, `${i}`)}</p>}
          {under(i)}
        </div>
      );
    }
    return (
      <div key={i} className={p.t === "item" ? "ans-t item" : "ans-t"} style={style}>
        <p>{draw(p.kids, i, `${i}`)}</p>
        {under(i)}
      </div>
    );
  };

  // An answer all in sentences still shows the restaurants it names.
  const others = parts.some((p) => p.t === "pick") ? [] : unplaced(parts).flatMap((key) => {
    const at = place(key);
    return at ? [{ key, at }] : [];
  });

  return (
    <div className="ans" aria-hidden={reply ? undefined : true}>
      {parts.map(drawn)}
      {reply && parts.length === 0 && <p className="ans-t">No answer came back.</p>}
      {reply && others.length > 0 && (
        <ul className="named">
          {others.map(({ key, at }) => (
            <li key={key} className={`pick-c${selected === key ? " open" : ""}${hot === key ? " hot" : ""}`} data-key={key} {...light(key)}>
              <Hit href={placeHref(key)} onClick={go(key)} place={at} current={selected === key} />
            </li>
          ))}
        </ul>
      )}
      {reply?.notes.map((n, i) => <p key={`n${i}`} className="turn-small">{n}</p>)}
    </div>
  );
}

function Hit({ href, onClick, place: p, current }: { href: string; onClick: (e: React.MouseEvent) => void; place: { name: string; cuisine: string | null; area: string | null | undefined; pct: number | null }; current: boolean }) {
  return (
    <a className="hit" href={href} onClick={onClick} aria-current={current || undefined}>
      <span className="who"><span className="name">{p.name}</span><Facts of={[p.cuisine && cuisineLabel(p.cuisine), p.area]} /></span>
      <Score big pct={p.pct} />
    </a>
  );
}

/** The comment a number stands for, opening under the words that cite it.
 *  It is kept while it folds away. */
function Cited({ mention, name, dev }: { mention: Mention | null; name?: string | null; dev: boolean }) {
  const last = useRef<{ mention: Mention; name?: string } | null>(null);
  if (mention) last.current = { mention, name: name ?? undefined };
  const { current: was } = last;
  return (
    <div className={mention ? "fold on" : "fold"}>
      <div>{was && <ul className="cited"><CommentCard key={was.mention.comment_id} mention={was.mention} name={was.name} dev={dev} /></ul>}</div>
    </div>
  );
}
