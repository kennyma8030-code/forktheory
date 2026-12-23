import { useCallback, useState } from "react";
import { api } from "../api/client";
import { useFetch } from "./useFetch";

export function useCities() {
  const [tries, setTries] = useState(0);
  const found = useFetch(`cities|${tries}`, (signal) => api.cities(signal));
  return { ...found, retry: useCallback(() => setTries((n) => n + 1), []) };
}
