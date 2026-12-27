import { api } from "../api/client";
import type { Facets, HoodGroup } from "../api/types";
import { useFetch } from "./useFetch";

/** One city's filter values; null while on the landing page, which has no filters. */
export function useFacets(city: string | null) {
  return useFetch<Facets>(city && `facets|${city}`, (signal, show) => api.facets(signal, show));
}

const NONE: HoodGroup[] = [];

/** One city's neighborhoods, under their boroughs. Empty until they come, and
 *  if they do not: the filter then offers the boroughs alone. */
export function useHoods(city: string | null): HoodGroup[] {
  const s = useFetch<HoodGroup[]>(city && `hoods|${city}`, (signal, show) => api.hoods(signal, show));
  return s.current && s.data ? s.data : NONE;
}
