import { Seg } from "../ui/Tabs";

const WAYS = [{ id: "places", label: "Places" }, { id: "answer", label: "Answer" }] as const;

/** The two things a line in the search bar can come to, for a reader who
 *  wanted the other one. */
export function Ways({ value, onChange }: { value: "places" | "answer"; onChange: () => void }) {
  return <Seg tabs={WAYS} value={value} label="Show" onChange={(to) => to !== value && onChange()} />;
}
