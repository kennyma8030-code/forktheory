import { useEffect, useState } from "react";

/** `value`, or the last one there was for `ms` after it is gone: what a panel
 *  goes on showing while it is on its way out. */
export function useLinger<T>(value: T | null, ms: number): T | null {
  const [last, setLast] = useState(value);
  // Set while drawing, so that a new value is never a frame late.
  if (value !== null && last !== value) setLast(value);
  useEffect(() => {
    if (value !== null || last === null) return;
    const t = window.setTimeout(() => setLast(null), ms);
    return () => window.clearTimeout(t);
  }, [value, last, ms]);
  return value ?? last;
}
