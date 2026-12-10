import { useEffect, useState } from "react";

import { api } from "./api";

export interface Fetched<T> {
  data: T | null;
  failed: boolean;
}

/** GET a path. Refetches when the path or reloadKey changes. State is only set in callbacks. */
export function useApi<T>(path: string, reloadKey = 0): Fetched<T> {
  const [state, setState] = useState<Fetched<T>>({ data: null, failed: false });
  useEffect(() => {
    let cancelled = false;
    api<T>(path)
      .then((data) => {
        if (!cancelled) setState({ data, failed: false });
      })
      .catch(() => {
        if (!cancelled) setState((s) => ({ ...s, failed: true }));
      });
    return () => {
      cancelled = true;
    };
  }, [path, reloadKey]);
  return state;
}