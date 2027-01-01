import { useEffect, useState } from "react";

/** Seconds since `since`, ticking ten times a second while mounted. */
export function useElapsed(since: number) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 100);
    return () => clearInterval(id);
  }, []);
  return Math.max(0, (now - since) / 1000);
}
