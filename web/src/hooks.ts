import { useEffect, useRef, useState } from "react";
import { api } from "./api";

/* Every page used to hand-roll the same loading/error pair; these two cover the
   read and the poll cases, with the "last write wins" guard they all needed. */

export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(path !== null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!path) { setLoading(false); return; }
    let alive = true;
    setLoading(true);
    api.get<T>(path)
      .then((d) => { if (alive) { setData(d); setError(null); } })
      .catch((e) => { if (alive) setError(String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [path, tick]);

  return { data, error, loading, reload: () => setTick((t) => t + 1) };
}

export function usePolling<T>(path: string | null, ms: number,
                             stop?: (data: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const stopRef = useRef(stop);
  stopRef.current = stop;

  useEffect(() => {
    if (!path) { setData(null); return; }
    let alive = true;
    let timer: number | undefined;
    const tick = async () => {
      try {
        const d = await api.get<T>(path);
        if (!alive) return;
        setData(d);
        setError(null);
        if (stopRef.current?.(d)) return;
      } catch (e) {
        if (alive) setError(String(e));
      }
      if (alive) timer = window.setTimeout(tick, ms);
    };
    tick();
    return () => { alive = false; if (timer) window.clearTimeout(timer); };
  }, [path, ms]);

  return { data, error };
}
