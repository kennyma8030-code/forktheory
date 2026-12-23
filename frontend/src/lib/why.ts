// Why a restaurant is in a search's answer, in a few words of a comment: the
// sentence that has most of what was searched for, cut to about two lines
// round it. Pure, so it is tested on its own (frontend/tests/why.test.ts).
import type { SearchResponse } from "../api/types";
import type { Piece } from "./find.ts";

/** About two lines of a card. */
const ROOM = 96;
/** A sentence shorter than this says too little to stand for a comment. */
const SHORT = 24;

// Words that describe no place. The server leaves the same kind out of a text
// match (app/search.py TEXT_STOP); this is only for what is marked.
const FILLER = new Set(
  ("a an and any anyone are around as at be best but by can do does eat find food for from get go good great has have how i in is it like looking me my near need not of on or place places " +
    "recommend recommendations restaurant restaurants should some spot spots that the there to up was we what when where which who with without would you your nyc").split(" "),
);

/** The words to look for in the comments: the ones the server matched, or
 *  what the query came down to once it was read. */
export function whyTerms(query: string, data: Pick<SearchResponse, "matched" | "parse">): string[] {
  const { matched, parse } = data;
  const said = matched?.words.length ? matched.words.join(" ")
    : [parse?.search_text, ...(parse?.include ?? []).map((f) => f.value)].filter(Boolean).join(" ") || query;
  const words = said.toLowerCase().match(/[\p{L}\p{N}][\p{L}\p{N}'’]*/gu) ?? [];
  return [...new Set(words)].filter((w) => w.length > 1 && !FILLER.has(w));
}

/** A pattern for any of the words, whole, and one or many of the thing:
 *  "dumplings" finds a dumpling, and "ate" is not found in "chocolate". */
function pattern(terms: string[]): RegExp | null {
  const stems = terms.map((t) => (t.length > 3 && /[^s]s$/.test(t) ? t.slice(0, -1) : t).replace(/[^\p{L}\p{N}]/gu, "['’]?"));
  if (!stems.length) return null;
  return new RegExp(`(?<![\\p{L}\\p{N}])(?:${stems.join("|")})(?:e?s|['’]s)?(?![\\p{L}\\p{N}])`, "giu");
}

/** Reddit's markup and line breaks out, and what is quoted from someone else. */
const plain = (body: string) => body
  .replace(/^\s*(?:>|&gt;).*$/gm, "")
  .replace(/\[([^\]\n]+)\]\([^)\s]+\)/g, "$1")
  .replace(/https?:\/\/\S+/g, "")
  .replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&#x200B;/gi, "")
  .replace(/\\([^\w\s])/g, "$1")
  .replace(/[*~^`#]+/g, "");

const sentences = (body: string) => plain(body).split(/(?<=[.!?])\s+|\n+/).map((s) => s.replace(/\s+/g, " ").trim()).filter((s) => /[\p{L}\p{N}]/u.test(s));

function cut(s: string, at: number): string {
  if (s.length <= ROOM) return s;
  let from = Math.max(0, Math.min(at - Math.round(ROOM / 3), s.length - ROOM));
  if (from) from = s.indexOf(" ", from) + 1;
  let to = Math.min(s.length, from + ROOM);
  if (to < s.length) to = Math.max(s.lastIndexOf(" ", to), from + 1);
  return `${from ? "…" : ""}${s.slice(from, to).replace(/[\s,;:]+$/, "")}${to < s.length ? "…" : ""}`;
}

/** The words to show, in pieces, the ones looked for apart. Null when there
 *  is no comment with any words in it. With none of the words in any of
 *  them, which a match by meaning allows, it is how the closest one starts. */
export function excerpt(bodies: (string | null)[], terms: string[]): Piece[] | null {
  const re = pattern(terms);
  const all = bodies.flatMap((b) => sentences(b ?? ""));
  if (!all.length) return null;
  let best = all.find((s) => s.length >= SHORT) ?? all[0], most = 0, at = 0;
  if (re) {
    for (const s of all) {
      const hits = [...s.matchAll(re)];
      const n = new Set(hits.map((h) => h[0].toLowerCase())).size - (s.length < SHORT ? 0.5 : 0);
      if (hits.length && n > most) [best, most, at] = [s, n, hits[0].index ?? 0];
    }
  }
  const text = cut(best, at);
  const out: Piece[] = [];
  let i = 0;
  for (const m of re ? text.matchAll(re) : []) {
    const start = m.index ?? 0;
    if (start > i) out.push({ text: text.slice(i, start), hit: false });
    out.push({ text: m[0], hit: true });
    i = start + m[0].length;
  }
  if (i < text.length) out.push({ text: text.slice(i), hit: false });
  return out;
}
