import { api } from "../api/client";
import type { RestaurantDetail } from "../api/types";
import { currentCity } from "../state/city";
import { useFetch } from "./useFetch";

export function useRestaurant(entityKey: string | null) {
  const state = useFetch<RestaurantDetail>(entityKey && `${currentCity()}|${entityKey}`, (_, show) => api.restaurant(entityKey as string, show));
  // useFetch keeps the last result while loading; never show one
  // restaurant's details under another's name.
  const data = state.current && state.data?.entity_key === entityKey ? state.data : null;
  return { ...state, data };
}
