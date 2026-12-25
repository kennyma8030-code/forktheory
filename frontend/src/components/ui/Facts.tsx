/** Short facts about a place in one quiet line, told apart by the space between
 *  them and never by a comma. One that is missing leaves no gap, and with none
 *  at all the line keeps its height. */
export function Facts({ of, className = "" }: { of: (string | null | undefined)[]; className?: string }) {
  const said = of.filter((f): f is string => !!f);
  return <span className={`meta facts ${className}`.trim()}>{said.length ? said.map((f) => <span key={f}>{f}</span>) : "\u00a0"}</span>;
}
