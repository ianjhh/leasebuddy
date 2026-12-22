import { useEffect, useState } from "react";
import { getServerConfig } from "@/lib/api";
import { ServerConfig } from "@/lib/types";

const RETRY_MS = 3000;
const REQUEST_TIMEOUT_MS = 90_000; // A sleeping free-tier host holds the first request while it starts
const SLOW_AFTER_MS = 2000;
const GIVE_UP_AFTER_MS = 180_000;

type ServerState = "connecting" | "waking" | "ready" | "offline";

// Loads the server's limits, and keeps trying while the server wakes up.
export function useServerConfig() {
  const [config, setConfig] = useState<ServerConfig | null>(null);
  const [state, setState] = useState<ServerState>("connecting");

  useEffect(() => {
    const stop = new AbortController();
    const startedAt = Date.now();
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    const slowTimer = setTimeout(() => setState("waking"), SLOW_AFTER_MS);

    const load = async () => {
      try {
        const signal = AbortSignal.any([stop.signal, AbortSignal.timeout(REQUEST_TIMEOUT_MS)]);
        const loaded = await getServerConfig(signal);
        clearTimeout(slowTimer);
        setConfig(loaded);
        setState("ready");
      } catch {
        if (stop.signal.aborted) return;
        if (Date.now() - startedAt > GIVE_UP_AFTER_MS) {
          setState("offline");
          return;
        }
        retryTimer = setTimeout(load, RETRY_MS);
      }
    };
    load();

    return () => {
      stop.abort();
      clearTimeout(slowTimer);
      clearTimeout(retryTimer);
    };
  }, []);

  return { config, state };
}
