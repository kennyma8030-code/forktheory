import { useEffect, useState } from "react";
import { loadNames, type Entry } from "../lib/search";

export type Names = ReadonlyMap<string, Entry>;

const maps = new WeakMap<Entry[], Names>();

/**
 * Every restaurant the city's search knows, by key (lib/search.ts loadNames,
 * which asks for them once). A search's answer and an Ask answer name places
 * without their score or neighborhood, and both are here. Null until they
 * have come, and for good if they do not: the page then says less. `on`
 * false leaves them unasked for, on a page that has no use for them.
 */
export function useNames(city: string, on = true): Names | null {
  const [got, setGot] = useState<{ city: string; names: Names } | null>(null);
  useEffect(() => {
    if (!on) return;
    let here = true;
    loadNames(city).then(
      (entries) => {
        let names = maps.get(entries);
        if (!names) maps.set(entries, (names = new Map(entries.map((e) => [e.key, e]))));
        if (here) setGot({ city, names });
      },
      () => {},
    );
    return () => {
      here = false;
    };
  }, [city, on]);
  return got?.city === city ? got.names : null;
}
