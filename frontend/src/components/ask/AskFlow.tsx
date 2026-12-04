import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { AskTrace, AskTraceCall, AskTraceTurn, AskTraceWave } from "../../api/types";
import {
  callAnchor, callLabel, cellText, clip, facts, finalWords, fmtInt, fmtMs, fmtTick, fmtUsd, formatSql, objectsTable, placeRequest, plural, prettyJson, readRequest,
  removedWhy, replySet, searchFilters, searchGrouping, searchQueries, setLinks, sqlResult, STATUS_WORDS, stopWords, tableOf,
  timeline, tokenLine, toolSpan, usersOf, type Table,
} from "../../lib/askFlow";
import { Icon } from "../Icon";
import "./AskFlow.css";

/**
 * ?dev=1's view of how one answer was made, read top to bottom: the request
 * in six numbers, a timeline of every model turn and tool call, then each
 * wave in turn with its calls folded to a line, and what the citation check
 * did. Everything is drawn from elements: replies hold Reddit text, which is
 * never handed to the page as markup.
 *
 * Loaded only when the dev view is on (AskView imports it lazily), so a
 * reader's page never fetches it.
 */
export default function AskFlow({ trace }: { trace: AskTrace }) {
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const toggle = (id: string) => setOpen((s) => {
    const next = new Set(s);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });
  // Opens a call and brings it into view, once it is drawn open.
  const [goTo, setGoTo] = useState<string | null>(null);
  const jump = (id: string) => {
    setOpen((s) => (s.has(id) ? s : new Set(s).add(id)));
    setGoTo(id);
  };
  useEffect(() => {
    if (!goTo) return;
    const el = document.getElementById(goTo.startsWith("wave-") ? `ask-flow-${goTo}` : callAnchor(goTo));
    const smooth = !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el?.scrollIntoView({ block: "start", behavior: smooth ? "smooth" : "auto" });
    el?.querySelector<HTMLElement>("button")?.focus({ preventScroll: true });
    setGoTo(null);
  }, [goTo]);

  return (
    <div className="flow">
      <Summary trace={trace} />
      <TimelineView trace={trace} onJump={jump} />
      {trace.waves.map((w) => (
        <WaveView key={w.n} trace={trace} wave={w} open={open} onToggle={toggle} onJump={jump} />
      ))}
      <After trace={trace} />
    </div>
  );
}

// ---- The summary strip ----

function Summary({ trace }: { trace: AskTrace }) {
  return (
    <section className="flow-sum" aria-label="The request">
      <dl className="flow-facts">
        {facts(trace).map((f) => (
          <div key={f.label} className="flow-fact">
            <dt>{f.label}</dt>
            <dd className="flow-fact-v">{f.value}</dd>
            {f.sub && (
              <dd className="flow-fact-s">
                {/* A percentage reads in the names' ink, as every score on the site does. */}
                {f.sub.split(/(\d+%)/).map((part, i) => (i % 2 ? <b key={i} className="flow-pct">{part}</b> : part))}
              </dd>
            )}
          </div>
        ))}
      </dl>
      <div className="flow-sum-row">
        <span className="flow-quiet">
          Trace {fmtInt(trace.size)} characters
          {trace.totals.daily_cap === "per_process" ? ", daily cap per process" : trace.totals.daily_cap === "shared" ? ", daily cap shared" : ""}
          {trace.totals.answered_by.length > 0 && `, answered in part by ${trace.totals.answered_by.join(", ")}`}
        </span>
        <CopyButton text={() => prettyJson(trace)} label="Copy all as JSON" />
      </div>
    </section>
  );
}

// ---- The timeline ----

function TimelineView({ trace, onJump }: { trace: AskTrace; onJump: (id: string) => void }) {
  const t = useMemo(() => timeline(trace), [trace]);
  return (
    <section className="flow-tl" aria-label="Timeline">
      <div className="flow-head">
        <h4 className="flow-h">Timeline</h4>
        <span className="flow-legend" aria-hidden="true">
          <span><span className="flow-key model" />Model</span>
          <span><span className="flow-key tool" />Tool</span>
          <span><span className="flow-key tool bad" />Did not succeed</span>
        </span>
      </div>
      <div className="flow-axis" aria-hidden="true">
        <span />
        <span className="flow-axis-track">
          {t.ticks.map((v) => (
            <span key={v} className="flow-tick" style={{ left: `${(100 * v) / t.axis}%` }}>{fmtTick(v)}</span>
          ))}
        </span>
      </div>
      {t.waves.map((w) => (
        <div key={w.n} className="flow-tl-wave">
          <p className="flow-tl-label">Wave {w.n}</p>
          {w.rows.map((r) => (
            <button
              key={r.key} type="button" className="flow-tl-row"
              onClick={() => onJump(r.callId ?? `wave-${w.n}`)}
              aria-label={`${r.label}, ${fmtMs(r.ms)}${r.status && r.status !== "ok" ? `, ${STATUS_WORDS[r.status]}` : ""}`}
            >
              <span className="flow-tl-name">
                <span className={r.kind === "model" ? "flow-tl-who model" : "flow-tl-who"}>{r.label}</span>
                <span className="flow-num">{fmtMs(r.ms)}</span>
                {r.usd !== null && <span className="flow-num flow-quiet">{fmtUsd(r.usd)}</span>}
                {r.status && r.status !== "ok" && <span className="flow-bad-word">{STATUS_WORDS[r.status]}</span>}
              </span>
              <span className="flow-tl-track">
                <span
                  className={`flow-bar ${r.kind}${r.status && r.status !== "ok" ? " bad" : ""}`}
                  style={{ left: `${r.bar.left}%`, width: `${r.bar.width}%` }}
                />
              </span>
            </button>
          ))}
        </div>
      ))}
    </section>
  );
}

// ---- Wave by wave ----

interface WaveProps {
  trace: AskTrace;
  wave: AskTraceWave;
  open: Set<string>;
  onToggle: (id: string) => void;
  onJump: (id: string) => void;
}

function WaveView({ trace, wave, open, onToggle, onJump }: WaveProps) {
  const span = toolSpan(wave);
  return (
    <section className="flow-wave" id={`ask-flow-wave-${wave.n}`} aria-label={`Wave ${wave.n}`}>
      <div className="flow-head">
        <h4 className="flow-h">Wave {wave.n}</h4>
        <span className="flow-quiet">
          model {fmtMs(wave.model.ms)}
          {wave.calls.length > 0 && `, ${plural(wave.calls.length, "tool call")} in ${fmtMs(span)}`}
        </span>
      </div>
      <Turn turn={wave.model} />
      {wave.calls.length > 0 && (
        <ol className="flow-calls">
          {wave.calls.map((c) => (
            <CallView key={c.id} trace={trace} call={c} open={open.has(c.id)} onToggle={() => onToggle(c.id)} onJump={onJump} />
          ))}
        </ol>
      )}
    </section>
  );
}

function Turn({ turn }: { turn: AskTraceTurn }) {
  return (
    <div className="flow-turn">
      <div className="flow-line">
        <span className="flow-chip model">Model</span>
        <span className="flow-grow">
          {stopWords(turn.stop)}
          {turn.tool_calls > 0 && `: ${plural(turn.tool_calls, "call")}`}
          {turn.final && <span className="flow-flag"> Final call, forced by {finalWords(turn.final_reason)}</span>}
        </span>
        <span className="flow-num">{fmtMs(turn.ms)}, {fmtUsd(turn.usd)}</span>
      </div>
      <p className="flow-quiet">
        {tokenLine(turn.tokens)}
        {turn.effort && `; effort ${turn.effort}`}
        {`; ${plural(turn.thinking_blocks, "thinking block")}, not shown`}
        {turn.answered_by && `; answered by ${turn.answered_by}`}
      </p>
      {turn.text.trim() && (
        <div className="flow-said">
          <LongText text={turn.text} limit={420} />
          {turn.text_chars > turn.text.length && <p className="flow-quiet">Cut at {fmtInt(turn.text.length)} of {fmtInt(turn.text_chars)} characters.</p>}
        </div>
      )}
    </div>
  );
}

interface CallProps {
  trace: AskTrace;
  call: AskTraceCall;
  open: boolean;
  onToggle: () => void;
  onJump: (id: string) => void;
}

function headline(c: AskTraceCall): string {
  if (c.status !== "ok") return c.message ?? "";
  if (c.tool === "sql" && typeof c.args.sql === "string") return c.args.sql;
  return c.summary ?? "";
}

function CallView({ trace, call: c, open, onToggle, onJump }: CallProps) {
  const bad = c.status !== "ok";
  const uses = setLinks(trace, c);
  return (
    <li id={callAnchor(c.id)} className={bad ? "flow-call bad" : "flow-call"}>
      <button type="button" className="flow-call-head" aria-expanded={open} onClick={onToggle}>
        <span className="flow-chip">{callLabel(trace, c.id).replace(/ in wave \d+$/, "")}</span>
        <span className="flow-call-sum">
          {bad && <b className="flow-bad-word">{STATUS_WORDS[c.status]}: </b>}
          {clip(headline(c).replace(/\s+/g, " "), 140).head}
        </span>
        <span className="flow-num">{fmtMs(c.ms)}</span>
        <Icon name="right" size={12} stroke={2.4} className="flow-chev" />
      </button>
      {(uses.length > 0 || c.saved.length > 0) && (
        <p className="flow-links">
          {uses.map((u) => (
            <span key={`u${u.name}`}>
              Uses <b>{u.name}</b>
              {u.tool && (
                <>
                  {" "}from{" "}
                  <button type="button" className="flow-link" onClick={() => onJump(u.by)}>{callLabel(trace, u.by)}</button>
                </>
              )}
            </span>
          ))}
          {c.saved.map((s) => {
            const users = usersOf(trace, s.name);
            return (
              <span key={`s${s.name}`}>
                Saved <b>{s.name}</b>{s.rows !== null && `, ${plural(s.rows, "row")}`}
                {users.length > 0 && (
                  <>
                    , used by{" "}
                    {users.map((x, i) => (
                      <span key={x.call.id}>
                        {i > 0 && ", "}
                        <button type="button" className="flow-link" onClick={() => onJump(x.call.id)}>{callLabel(trace, x.call.id)}</button>
                      </span>
                    ))}
                  </>
                )}
              </span>
            );
          })}
        </p>
      )}
      {open && <CallDetail call={c} />}
    </li>
  );
}

function CallDetail({ call: c }: { call: AskTraceCall }) {
  const [raw, setRaw] = useState(false);
  return (
    <div className="flow-detail">
      {c.status !== "ok" && (
        <div className="flow-error" role="note">
          <p className="flow-label">{STATUS_WORDS[c.status]}: what the model was told</p>
          <p>{c.message}</p>
        </div>
      )}
      {c.tool === "search" ? <SearchDetail call={c} />
        : c.tool === "sql" ? <SqlDetail call={c} />
        : c.tool === "place" ? <Request lines={placeRequest(c.args)} reply={c.reply} />
        : c.tool === "read" ? <Request lines={readRequest(c.args)} reply={c.reply} />
        : <Request lines={[]} reply={c.reply} />}
      <p className="flow-quiet">
        {c.chars !== null && `${fmtInt(c.chars)} characters sent to the model`}
        {c.cut_for_model && "; cut at 32,000 by the loop"}
        {c.usd ? `; ${fmtUsd(c.usd)} embedding` : ""}
        {`; started at ${fmtMs(c.at)}`}
      </p>
      {c.reply_cut && (
        <p className="flow-quiet">
          Shortened here from {fmtInt(c.reply_size ?? 0)} characters: {c.reply_cut.join("; ")}. Copy all has the same.
        </p>
      )}
      <div className="flow-raw-row">
        <button type="button" className="flow-small" aria-pressed={raw} onClick={() => setRaw((v) => !v)}>
          {raw ? "Hide raw" : "Raw"}
        </button>
        <CopyButton text={() => prettyJson({ tool: c.tool, args: c.args, reply: c.reply ?? null })} label="Copy call" />
      </div>
      {raw && (
        <>
          <p className="flow-label">Arguments</p>
          <pre className="flow-code">{prettyJson(c.args)}</pre>
          <p className="flow-label">Reply</p>
          <pre className="flow-code">{c.reply === undefined ? "none" : prettyJson(c.reply)}</pre>
        </>
      )}
    </div>
  );
}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);

function SearchDetail({ call: c }: { call: AskTraceCall }) {
  const queries = searchQueries(c);
  const reply = isObj(c.reply) ? c.reply : null;
  const filters = searchFilters(c.args);
  const set = replySet(reply);
  const matched = reply && isObj(reply.matched) ? reply.matched : null;
  const preview = reply && isObj(reply.preview) ? reply.preview : null;
  const table = tableOf(preview);
  const notes = reply && Array.isArray(reply.notes) ? reply.notes.filter((n): n is string => typeof n === "string") : [];
  return (
    <>
      <DataTable
        table={{
          columns: ["", "kind", "words", "hits", "in set", "status"],
          rows: queries.map((q) => [q.id, q.kind, q.text, q.hits, q.inSet, q.note ? `${q.status}, ${q.note}` : q.status]),
        }}
        numeric={[3, 4]}
      />
      <dl className="flow-kv">
        <div className="flow-kv-row">
          <dt>Filters</dt>
          <dd>{filters.length ? filters.join("; ") : "none"}</dd>
        </div>
        <div className="flow-kv-row">
          <dt>Preview</dt>
          <dd>{searchGrouping(c.args)}</dd>
        </div>
        {matched && (
          <div className="flow-kv-row">
            <dt>Matched</dt>
            <dd>
              {plural(Number(matched.comments ?? 0), "comment")} from {plural(Number(matched.people ?? 0), "person", "people")} about{" "}
              {plural(Number(matched.places ?? 0), "place")}
            </dd>
          </div>
        )}
        {set && (
          <div className="flow-kv-row">
            <dt>Saved</dt>
            <dd>
              <b>{set.name}</b>{set.rows !== null && `, ${plural(set.rows, "row")}`}{set.truncated && ", cut"}
              {set.columns.length > 0 && <span className="flow-quiet">; columns {set.columns.map((x) => x.split(" ")[0]).join(", ")}</span>}
            </dd>
          </div>
        )}
      </dl>
      {table && table.rows.length > 0 && (
        <>
          <p className="flow-label">
            Preview: {plural(table.rows.length, "row")}
            {typeof preview?.total === "number" && ` of ${fmtInt(preview.total)}`}
          </p>
          <DataTable table={table} />
        </>
      )}
      <Notes notes={notes} />
    </>
  );
}

function SqlDetail({ call: c }: { call: AskTraceCall }) {
  const r = sqlResult(c.reply);
  const sql = typeof c.args.sql === "string" ? c.args.sql : "";
  const rest = Object.entries(c.args).filter(([k]) => k !== "sql");
  return (
    <>
      <pre className="flow-code flow-sql">{formatSql(sql)}</pre>
      {rest.length > 0 && <p className="flow-quiet">{rest.map(([k, v]) => `${k.replace(/_/g, " ")}: ${cellText(v)}`).join("; ")}</p>}
      {c.reply !== undefined && (
        <>
          <p className="flow-label">
            {r.rowCount !== null ? `${plural(r.rowCount, "row")} sent` : "Result"}
            {r.more && ", more not sent"}
            {r.trimmed > 0 && `, ${plural(r.trimmed, "long cell")} trimmed`}
            {r.saved && `, saved as ${r.saved.name}${r.saved.rows !== null ? ` (${plural(r.saved.rows, "row")})` : ""}`}
          </p>
          {r.table && <DataTable table={r.table} />}
          <Notes notes={r.notes} />
        </>
      )}
    </>
  );
}

function Request({ lines, reply }: { lines: string[]; reply: unknown }) {
  return (
    <>
      {lines.length > 0 && (
        <ul className="flow-req">
          {lines.map((l, i) => <li key={i}><LongText text={l} limit={240} /></li>)}
        </ul>
      )}
      {reply !== undefined && (
        <div className="flow-reply">
          <Value v={reply} depth={0} />
        </div>
      )}
    </>
  );
}

/** Any reply as tidy keys and values: objects as a list of fields, a list
 *  of like objects or an SQL-shaped part as a table, text clipped. Past a
 *  few levels it is compact JSON, which Raw shows whole. */
function Value({ v, depth }: { v: unknown; depth: number }): ReactNode {
  if (v === null || typeof v !== "object") {
    if (typeof v === "string") return <LongText text={v} limit={280} />;
    return <span className={v === null ? "flow-null" : "flow-num"}>{cellText(v)}</span>;
  }
  if (depth >= 6) return <code className="flow-inline">{clip(JSON.stringify(v), 200).head}</code>;
  if (Array.isArray(v)) {
    if (!v.length) return <span className="flow-null">none</span>;
    const t = objectsTable(v);
    if (t) return <DataTable table={t} />;
    if (v.every((x) => x === null || typeof x !== "object")) return <LongText text={cellText(v)} limit={280} />;
    return (
      <ol className="flow-items">
        {v.map((x, i) => <li key={i}><Value v={x} depth={depth + 1} /></li>)}
      </ol>
    );
  }
  const table = tableOf(v);
  const entries = Object.entries(v).filter(([k]) => !(table && (k === "columns" || k === "rows")));
  if (depth === 0 && !table) {
    // A reply's own parts are sections, named over their contents, so the
    // contents keep the whole width.
    return (
      <div className="flow-sections">
        {entries.map(([k, x]) => (
          <Fragment key={k}>
            <p className="flow-label">{k.replace(/_/g, " ")}</p>
            <Value v={x} depth={depth + 1} />
          </Fragment>
        ))}
      </div>
    );
  }
  return (
    <>
      {table && <DataTable table={table} />}
      {entries.length > 0 && (
        <dl className="flow-kv">
          {entries.map(([k, x]) => (
            <div key={k} className="flow-kv-row">
              <dt>{k.replace(/_/g, " ")}</dt>
              <dd><Value v={x} depth={depth + 1} /></dd>
            </div>
          ))}
        </dl>
      )}
    </>
  );
}

function DataTable({ table, numeric = [] }: { table: Table; numeric?: number[] }) {
  const isNum = (i: number) => numeric.includes(i) || table.rows.every((r) => r[i] === null || r[i] === undefined || typeof r[i] === "number");
  return (
    <div className="flow-table-wrap">
      <table className="flow-table">
        <thead>
          <tr>{table.columns.map((c, i) => <th key={i} className={isNum(i) ? "n" : undefined}>{c}</th>)}</tr>
        </thead>
        <tbody>
          {table.rows.map((r, i) => (
            <tr key={i}>
              {table.columns.map((_, j) => (
                <td key={j} className={isNum(j) ? "n" : r[j] === null || r[j] === undefined ? "flow-null" : undefined}>
                  {r[j] === null || r[j] === undefined ? "null" : <LongText text={cellText(r[j])} limit={160} />}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Notes({ notes }: { notes: string[] }) {
  if (!notes.length) return null;
  return (
    <ul className="flow-notes">
      {notes.map((n, i) => <li key={i}>{n}</li>)}
    </ul>
  );
}

// ---- After the waves ----

function After({ trace }: { trace: AskTrace }) {
  const { kept, removed, lookup_failed } = trace.citations;
  return (
    <section className="flow-after" aria-label="After the last wave">
      <div className="flow-head">
        <h4 className="flow-h">Citation check</h4>
        <span className="flow-quiet">{fmtInt(kept.length)} kept, {fmtInt(removed.length)} removed</span>
      </div>
      {lookup_failed && <p>The lookup failed, so the markers the model was shown were kept unchecked.</p>}
      {kept.length > 0 && (
        <p className="flow-ids">
          {kept.map((k) => <span key={`${k.kind}${k.id}`} className="flow-id">{k.kind === "place" ? `p:${k.id}` : k.id}</span>)}
        </p>
      )}
      {removed.length > 0 && (
        <ul className="flow-removed">
          {removed.map((r) => (
            <li key={`${r.kind}${r.id}`}>
              <span className="flow-id bad">{r.kind === "place" ? `p:${r.id}` : r.id}</span>
              {" "}{r.kind === "place" ? "Place shown as plain text" : "Removed"}: {removedWhy(r.why)}.
            </li>
          ))}
        </ul>
      )}
      {trace.notes.length > 0 && (
        <>
          <h4 className="flow-h">Notes for the reader</h4>
          <Notes notes={trace.notes} />
        </>
      )}
      {trace.left_out.length > 0 && (
        <>
          <h4 className="flow-h">Not offered</h4>
          <ul className="flow-notes">
            {trace.left_out.map((l) => <li key={l.tool}><b>{l.tool}</b>: {l.why}</li>)}
          </ul>
        </>
      )}
    </section>
  );
}

// ---- Small parts ----

/** Text past `limit` characters, folded to its start with a way to unfold. */
function LongText({ text, limit }: { text: string; limit: number }) {
  const [all, setAll] = useState(false);
  const { head, more } = clip(text, limit);
  if (!more) return <span className="flow-text">{text}</span>;
  return (
    <span className="flow-text">
      {all ? text : head}{" "}
      <button type="button" className="flow-more" onClick={() => setAll((v) => !v)}>{all ? "show less" : "show more"}</button>
    </span>
  );
}

/** Copies `text()`, made only when asked: a whole trace is large. */
function CopyButton({ text, label }: { text: () => string; label: string }) {
  const [said, setSaid] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const copy = () => {
    const done = (s: string) => {
      setSaid(s);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setSaid(null), 1600);
    };
    try {
      navigator.clipboard.writeText(text()).then(() => done("Copied"), () => done("Could not copy"));
    } catch {
      done("Could not copy");
    }
  };
  return (
    <button type="button" className="flow-small" onClick={copy}>
      <span aria-live="polite">{said ?? label}</span>
    </button>
  );
}
