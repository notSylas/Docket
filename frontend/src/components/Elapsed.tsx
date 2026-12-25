import { useEffect, useState } from 'react';

/** Seconds since something started, shown once there is a wait worth naming. */
export function Elapsed({ since, after = 3 }: { since: number; after?: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return seconds < after ? null : <span className="elapsed">{seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`}</span>;
}
