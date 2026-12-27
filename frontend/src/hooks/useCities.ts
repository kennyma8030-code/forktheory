import { useCallback, useState } from "react";
import { api } from "../api/client";
import type { City } from "../api/types";
import { useFetch } from "./useFetch";

export function useCities() {
  const [tries, setTries] = useState(0);
  const found = useFetch<City[]>(`cities|${tries}`, (signal, show) => api.cities(signal, show));
  return { ...found, retry: useCallback(() => setTries((n) => n + 1), []) };
}
