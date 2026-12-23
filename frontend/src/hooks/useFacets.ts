import { api } from "../api/client";
import type { HoodGroup } from "../api/types";
import { useFetch } from "./useFetch";

/** One city's filter values; null while on the landing page, which has no filters. */
export function useFacets(city: string | null) {
  return useFetch(city && `facets|${city}`, (signal) => api.facets(signal));
}

const NONE: HoodGroup[] = [];

/** One city's neighborhoods, under their boroughs. Empty until they come, and
 *  if they do not: the filter then offers the boroughs alone. */
export function useHoods(city: string | null): HoodGroup[] {
  const s = useFetch(city && `hoods|${city}`, (signal) => api.hoods(signal));
  return s.current && s.data ? s.data : NONE;
}
