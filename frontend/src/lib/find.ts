// Finding words in a restaurant's comments: how what was typed is split into
// terms, and how a comment shows where they matched. The server narrows the
// list (app/queries.py find_terms, which this splits like); marking the
// matches is done here, on the text already loaded. Pure, so it is tested on
// its own (frontend/tests/find.test.ts).

export const FIND_TERMS = 8;
export const FIND_MIN = 2;

/** The words and "quoted phrases" of a search, in order, without repeats
 *  (case aside). A comment matches when it contains every one. */
export function findTerms(text: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const m of text.matchAll(/"([^"]*)"|(\S+)/g)) {
    const term = (m[1] !== undefined ? m[1] : m[2].replace(/^"+|"+$/g, "")).split(/\s+/).filter(Boolean).join(" ");
    if (term.length < FIND_MIN || seen.has(term.toLowerCase())) continue;
    seen.add(term.toLowerCase());
    out.push(term);
    if (out.length === FIND_TERMS) break;
  }
  return out;
}

export interface Piece {
  text: string;
  /** Part of a term that was searched for. */
  hit: boolean;
}

/** Every place a term occurs in `text`, case aside, as [start, end) spans in
 *  order with overlaps joined. A phrase matches across any run of spaces, as
 *  the server's does not need to: its text has the comment's own spacing. */
function spans(text: string, terms: string[]): [number, number][] {
  const lower = text.toLowerCase();
  const found: [number, number][] = [];
  for (const t of terms) {
    const needle = t.toLowerCase();
    if (!needle) continue;
    for (let i = lower.indexOf(needle); i !== -1; i = lower.indexOf(needle, i + needle.length)) found.push([i, i + needle.length]);
  }
  found.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const out: [number, number][] = [];
  for (const s of found) {
    const last = out[out.length - 1];
    if (last && s[0] <= last[1]) last[1] = Math.max(last[1], s[1]);
    else out.push([s[0], s[1]]);
  }
  return out;
}

/** `text` cut into the parts that matched a term and the parts between. */
export function marked(text: string, terms: string[]): Piece[] {
  const out: Piece[] = [];
  let at = 0;
  for (const [a, b] of spans(text, terms)) {
    if (a > at) out.push({ text: text.slice(at, a), hit: false });
    out.push({ text: text.slice(a, b), hit: true });
    at = b;
  }
  if (at < text.length || out.length === 0) out.push({ text: text.slice(at), hit: false });
  return out;
}

/** Where a long comment's folded text should start so that its first match
 *  shows: 0 when the match is within the first `fold` characters (or there
 *  is none), else a word boundary a little before the match. */
export function foldStart(text: string, terms: string[], fold: number, lead = 80): number {
  const first = spans(text, terms)[0];
  if (!first || first[1] <= fold) return 0;
  const from = Math.max(0, first[0] - lead);
  const space = text.indexOf(" ", from);
  return space !== -1 && space < first[0] ? space + 1 : from;
}
