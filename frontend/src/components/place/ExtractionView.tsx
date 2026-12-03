import { api } from "../../api/client";
import type { ExtractedMention, ExtractionFields } from "../../api/types";
import { useFetch } from "../../hooks/useFetch";
import { ago } from "../../lib/format";
import { levelText, shownFields, signed, type Field } from "../../lib/extraction";
import { currentCity } from "../../state/city";

function tone(n: number) {
  return n > 0 ? "ex-up" : n < 0 ? "ex-down" : "";
}

function Value({ field, m }: { field: Field; m: Partial<ExtractionFields> }) {
  const v = m[field.key];
  // In the whole schema an unfilled field is still listed, as what is stored.
  if (v == null) return <span className="ex-null">null</span>;
  switch (field.kind) {
    case "level":
      return <span className={`ex-chip ${tone(v as number)}`}>{levelText(v as number)}</span>;
    case "price":
      return <span className="ex-chip">{levelText(v as number, "price")}</span>;
    case "flag":
      return <span className={v ? "" : "ex-null"}>{String(v)}</span>;
    case "dishes": {
      const dishes = v as NonNullable<ExtractionFields["dish_opinions"]>;
      if (!dishes.length) return <span className="ex-null">[]</span>;
      return (
        <span className="ex-chips">
          {dishes.map((d, i) => (
            <span key={`${d.dish}${i}`} className={`ex-chip ${d.avoid ? "ex-down" : tone(d.level ?? 0)}`}>
              {d.dish}
              {d.level != null && ` ${signed(d.level)}`}
              {d.avoid && " (avoid)"}
            </span>
          ))}
        </span>
      );
    }
    case "notes": {
      const notes = v as NonNullable<ExtractionFields["notes"]>;
      if (!notes.length) return <span className="ex-null">[]</span>;
      return (
        <>
          {notes.map((n, i) => (
            <span key={i} className="ex-line">
              <i>{n.about}</i> {n.text}
            </span>
          ))}
        </>
      );
    }
    case "tags": {
      const tags = v as string[];
      if (!tags.length) return <span className="ex-null">[]</span>;
      return (
        <span className="ex-chips">
          {tags.map((t, i) => <span key={`${t}${i}`} className="ex-chip">{t}</span>)}
        </span>
      );
    }
    default:
      return <>{String(v)}</>;
  }
}

/** One mention's fields under the schema's own names: only the ones that
 *  say something, or with `full` every field of the schema as stored. */
export function ExtractionFieldList({ m, full }: { m: Partial<ExtractionFields>; full: boolean }) {
  const fields = shownFields(m, full);
  if (fields.length === 0) return <p className="ex-note">Named, with nothing else filled in.</p>;
  return (
    <dl className="ex-fields">
      {fields.map((f) => (
        <div key={f.key}>
          <dt>{f.label}</dt>
          <dd><Value field={f} m={m} /></dd>
        </div>
      ))}
    </dl>
  );
}

function Mention({ m, full }: { m: ExtractedMention; full: boolean }) {
  const typed = m.resolved_name && m.resolved_name.toLowerCase() !== m.restaurant_raw.toLowerCase() ? m.restaurant_raw : null;
  return (
    <div className="ex-m">
      <b>{m.resolved_name ?? m.restaurant_raw}</b>
      {typed && <span className="ex-raw"> typed “{typed}”</span>}
      <ExtractionFieldList m={m} full={full} />
    </div>
  );
}

/** What the extractor took from one comment or post, in place of its text:
 *  every place it read there, not only the one whose page this is. A
 *  debugging aid, only reachable with ?dev=1: it shows the rows of the
 *  city's v6 thread-mode prompt, and whether the item's latest read was
 *  that prompt's. */
export function ExtractionView({ itemId, full = false }: { itemId: string; full?: boolean }) {
  const { data, current, error } = useFetch(`${currentCity()}|${itemId}`, () => api.extraction(itemId));
  if (error) return <p className="ex ex-note">{error}</p>;
  if (!current || !data) return <p className="ex ex-note">Loading…</p>;

  const s = data.state;
  return (
    <div className="ex">
      {data.groups.length === 0 && (
        <p className="ex-note">
          {!s
            ? "Not extracted yet"
            : !s.this_prompt
              ? "Not read with this prompt; its last read was with a different one"
              : s.pending
                ? "In a batch under this prompt; no result yet"
                : s.failed
                  ? "Extraction failed"
                  : s.extracted_at
                    ? `No mentions extracted (read ${ago(s.extracted_at)})`
                    : "Not extracted yet"}
        </p>
      )}
      {data.groups.map((g) => (
        <section key={g.prompt_hash}>
          <p className="ex-label">{g.label}</p>
          {g.mentions.map((m) => (
            <Mention key={m.mention_id} m={m} full={full} />
          ))}
        </section>
      ))}
      {data.groups.length > 0 && s && !s.this_prompt && (
        <p className="ex-note">Read again since with a different prompt.</p>
      )}
      {data.groups.length > 0 && s && s.this_prompt && s.pending && (
        <p className="ex-note">In a batch to be read again; these rows are from the read before.</p>
      )}
    </div>
  );
}
