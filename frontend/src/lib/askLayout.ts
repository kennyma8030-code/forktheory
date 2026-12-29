// How an Ask answer is laid out: which of its paragraphs and list items are
// about one restaurant, and so are drawn as its card, and what is said of the
// lookups behind it. Pure, so it is tested on its own (frontend/tests).
import type { AskLookup, AskStep } from "../api/types";
import type { AskProgress } from "./ask.ts";
import type { Block, Inline } from "./askMarkup.ts";
import { capwords } from "./format.ts";
import { fold } from "./terms.ts";

/** One stretch of an answer, in order. `item` is a list item that is about no
 *  one restaurant. A pick's words leave out its name where the card over
 *  them already says it. */
export type Part =
  | { t: "p" | "item"; kids: Inline[] }
  | { t: "pick"; key: string; kids: Inline[] };

const placesIn = (xs: Inline[]): string[] => xs.flatMap((x) => (x.t === "place" ? [x.key] : x.t === "bold" ? placesIn(x.kids) : []));

/** The restaurant a stretch opens with, alone or in bold. */
function leading(kids: Inline[]): string | null {
  const first = kids.find((k) => k.t !== "text" || k.s.trim());
  if (first?.t === "place") return first.key;
  if (first?.t !== "bold") return null;
  const inner = first.kids.filter((k) => k.t !== "text" || k.s.trim());
  return inner[0]?.t === "place" && inner.length === 1 ? inner[0].key : null;
}

const upper = (s: string) => s.replace(/^\s*(\p{Ll})/u, (_, c: string) => c.toUpperCase());

/** "[Name]: what is said" is what is said; "[Name] is loud" keeps its name. */
function withoutName(kids: Inline[]): Inline[] {
  const at = kids.findIndex((k) => k.t !== "text" || k.s.trim());
  const next = kids[at + 1];
  if (next === undefined) return [];
  if (next.t !== "text" || !/^\s*(?::|[–—-]\s)/.test(next.s)) return kids;
  const s = upper(next.s.replace(/^\s*(?::|[–—-])\s*/, ""));
  return [...(s ? [{ t: "text" as const, s }] : []), ...kids.slice(at + 2)];
}

/** An answer's blocks as they are drawn. A restaurant gets one card in an
 *  answer, under the first stretch that is about it; `known` says which can
 *  have one. */
export function layAnswer(blocks: Block[], known: (key: string) => boolean): Part[] {
  const carded = new Set<string>();
  const part = (kids: Inline[], plain: "p" | "item"): Part => {
    const key = leading(kids), all = new Set(placesIn(kids));
    // "[A] and [B] are both loud" is about two, and so is a paragraph that names another later.
    const one = key !== null && (plain === "item" ? !joined(kids) : all.size === 1);
    if (!one || carded.has(key) || !known(key)) return { t: plain, kids };
    carded.add(key);
    return { t: "pick", key, kids: withoutName(kids) };
  };
  return blocks.flatMap((b) => (b.t === "p" ? [part(b.kids, "p")] : b.items.map((it) => part(it, "item"))));
}

function joined(kids: Inline[]): boolean {
  const flat = kids.flatMap((k) => (k.t === "bold" ? k.kids : [k])).filter((k) => k.t !== "text" || k.s.trim());
  return flat[1]?.t === "text" && /^\s*(?:,|&|\/|\+|,?\s*(?:and|or))\s*$/.test(flat[1].s) && flat[2]?.t === "place";
}

/** A run of citations (askMarkup.ts glue) with the stop that closes its words
 *  before the numbers and not after them: "too loud. 1", as a footnote is. */
export function afterStop(kids: Inline[]): Inline[] {
  const last = kids[kids.length - 1], word = kids[0];
  if (kids.length < 3 || last.t !== "text" || word.t !== "text" || !/^[.,;:!?]+$/.test(last.s)) return kids;
  return [{ t: "text", s: `${word.s.trimEnd()}${last.s}` }, ...kids.slice(1, -1)];
}

/** The restaurants an answer names and has no card for, each once. */
export const unplaced = (parts: Part[]): string[] => {
  const has = new Set(parts.flatMap((p) => (p.t === "pick" ? [p.key] : [])));
  return [...new Set(parts.flatMap((p) => placesIn(p.kids)))].filter((k) => !has.has(k));
};

export interface Look {
  id: string;
  label: string;
  state: "now" | "done" | "failed";
}

/** The longest a lookup's own words run in its line. Past this it is mostly
 *  the reader's question said again, so the line says only what is done. */
const SAID = 36;

const text = (v: unknown) => (typeof v === "string" ? v.trim() : "");
const texts = (v: unknown): string[] => (Array.isArray(v) ? v : [v]).map(text).filter(Boolean);

/** What a lookup is after, in plain words from what it was asked with. A
 *  place is given by key or by name; `nameOf` says how the site writes it.
 *  The model sends any JSON, so an argument of another type is left out. */
export function lookLabel({ tool, args: given }: AskLookup, nameOf: (key: string) => string = capwords, question = ""): string {
  // An old answer kept in the tab, or a call the model wrote badly, may have none.
  const args = given ?? {};
  // The first lookups are made with the question as it was asked, which stands just above.
  const own = (s: string) => fold(s) !== fold(question);
  const said = (before: string, words: string, bare: string) => (words && words.length <= SAID ? `${before} ${words.replace(/\s+/g, " ")}` : bare);
  const places = texts(args.places).map(nameOf).join(", ");
  switch (tool) {
    case "find":
      // With places it checks those for something, and looks for no others.
      if (places) return said("Checking", places, "");
      return said("Looking for places:", [text(args.query)].filter(Boolean).filter(own).join("") || [...texts(args.cuisine), ...texts(args.area), ...texts(args.check)].join(", "), "Looking for places");
    case "place":
      return said("Checking", places, "Checking places");
    case "comments": {
      const about = [...texts(args.about), ...texts(args.words)].filter(own).join(", "), place = text(args.place) && nameOf(text(args.place));
      return said("Reading comments on", about && place ? `${place}: ${about}` : about || place, texts(args.ids).length ? "Reading comments in full" : "Reading comments");
    }
    case "sql":
      return "Counting";
    default:
      return "Looking further";
  }
}

/** The lookups an answer took, those that read the same said once, in the
 *  order they first came: under way, done, or failed every time it was tried. */
export function looks(steps: (AskLookup & Pick<AskStep, "error">)[], looking: AskLookup[] = [], nameOf?: (key: string) => string, question?: string): Look[] {
  const out = new Map<string, Look>();
  for (const s of steps) {
    const label = lookLabel(s, nameOf, question), had = out.get(label);
    out.set(label, { id: label, label, state: s.error && had?.state !== "done" ? "failed" : "done" });
  }
  for (const l of looking) {
    const label = lookLabel(l, nameOf, question);
    out.set(label, { id: label, label, state: "now" });
  }
  return [...out.values()];
}

/** The same while an answer is still coming: whatever the model is doing
 *  between lookups is the last of them. */
export function looksNow(p: AskProgress | undefined, nameOf?: (key: string) => string, question?: string): Look[] {
  const seen = looks(p?.steps ?? [], p?.looking, nameOf, question);
  if (p?.looking.length) return seen;
  return [...seen, { id: "self", label: p?.text ? "Writing" : "Thinking", state: "now" }];
}
