// What the dev view shows of one extracted mention: which fields, in what
// order, and which of them count as saying something. Pure, so the rule for
// "said something" is tested without a browser (frontend/tests).
import type { ExtractionFields, LevelSort } from "../api/types.ts";

/** How a field's value is drawn. A level and a price are both -2..2, on
 *  different scales. */
export type FieldKind = "level" | "price" | "text" | "flag" | "dishes" | "notes" | "tags";

export interface Field {
  key: keyof ExtractionFields;
  /** The name the extraction schema gives it (prompts_v6/v6_schema.json),
   *  which is what someone reading the prompt beside this is looking for. */
  label: string;
  kind: FieldKind;
}

/** Every field of the schema, verdicts first. */
export const FIELDS: Field[] = [
  { key: "overall_level", label: "overall", kind: "level" },
  { key: "taste_level", label: "taste", kind: "level" },
  { key: "value_level", label: "value", kind: "level" },
  { key: "service_level", label: "service", kind: "level" },
  { key: "atmosphere_level", label: "atmosphere", kind: "level" },
  { key: "wait_level", label: "wait", kind: "level" },
  { key: "price_level", label: "price", kind: "price" },
  { key: "opinion", label: "opinion", kind: "text" },
  { key: "experience", label: "experience", kind: "text" },
  { key: "avoid", label: "avoid", kind: "flag" },
  { key: "dish_opinions", label: "dishes", kind: "dishes" },
  { key: "notes", label: "notes", kind: "notes" },
  { key: "tags", label: "tags", kind: "tags" },
  { key: "kind", label: "kind", kind: "text" },
  { key: "named_in", label: "named_in", kind: "text" },
  { key: "location", label: "location", kind: "text" },
  { key: "timeframe", label: "timeframe", kind: "text" },
  { key: "trend", label: "trend", kind: "text" },
  { key: "status", label: "status", kind: "text" },
  { key: "is_chain", label: "is_chain", kind: "flag" },
];

// What a required field holds when the comment gave the extractor nothing
// to put there. A level of 0 is not one of these: it is a middling verdict.
const DEFAULTS: Partial<Record<keyof ExtractionFields, unknown>> = {
  opinion: "none", experience: "none", avoid: false, kind: "restaurant", named_in: "comment",
  timeframe: "current", is_chain: false,
};

/** Whether the field says something: not null, not its default, not an empty list. */
export function isSet(key: keyof ExtractionFields, value: unknown): boolean {
  if (value == null) return false;
  if (Array.isArray(value)) return value.length > 0;
  return !(key in DEFAULTS) || DEFAULTS[key] !== value;
}

/** The fields to list: all of them, or only the ones that say something. */
export function shownFields(m: Partial<ExtractionFields>, full: boolean): Field[] {
  return full ? FIELDS : FIELDS.filter((f) => isSet(f.key, m[f.key]));
}

const LEVEL_NAMES = ["extreme_knock", "knock", "mixed", "praise", "superlative_praise"];
const PRICE_NAMES = ["very_cheap", "cheap", "moderate", "expensive", "very_expensive"];

export const signed = (n: number) => (n > 0 ? `+${n}` : n < 0 ? `−${-n}` : "0");

/** A stored level beside the word the extractor chose for it: "+2 superlative_praise". */
export function levelText(n: number, kind: "level" | "price" = "level"): string {
  const name = (kind === "price" ? PRICE_NAMES : LEVEL_NAMES)[n + 2];
  return name ? `${signed(n)} ${name}` : signed(n);
}

/** The extraction's levels a list of comments can be ordered by. */
export const LEVEL_SORTS: { value: LevelSort; label: string }[] = [
  { value: "overall", label: "Overall" },
  { value: "taste", label: "Taste" },
  { value: "value", label: "Value" },
  { value: "service", label: "Service" },
  { value: "atmosphere", label: "Atmosphere" },
  { value: "wait", label: "Wait" },
  { value: "price", label: "Price" },
];

export const isLevelSort = (s: string): s is LevelSort => LEVEL_SORTS.some((l) => l.value === s);
