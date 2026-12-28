// Dates and short phrases for lists. Pure, so they can be tested.
const clock = (d: Date) => d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
const day = (ms: number) => { const d = new Date(ms); return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime(); };
/** Whole days from today: -1 is yesterday. */
export const daysAway = (ms: number, now: number) => Math.round((day(ms) - day(now)) / 86400000);

export function friendlyWhen(ms: number | null | undefined, now = Date.now()): string {
  if (!ms) return '';
  const away = daysAway(ms, now), at = new Date(ms);
  if (away === 0) return `Today ${clock(at)}`;
  if (away === 1) return `Tomorrow ${clock(at)}`;
  if (away === -1) return `Yesterday ${clock(at)}`;
  const year = at.getFullYear() === new Date(now).getFullYear() ? undefined : 'numeric';
  return `${at.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short', year })}, ${clock(at)}`;
}

export function dayGroup(ms: number | undefined, now = Date.now()): 'Today' | 'Yesterday' | 'This week' | 'Older' {
  if (!ms) return 'Older';
  const away = daysAway(ms, now);
  return away >= 0 ? 'Today' : away === -1 ? 'Yesterday' : away > -7 ? 'This week' : 'Older';
}

/** For a list grouped by day: the time today and yesterday, the weekday this week, else the date. */
export function shortWhen(ms: number | undefined, now = Date.now()): string {
  if (!ms) return '';
  const away = daysAway(ms, now), at = new Date(ms);
  if (away >= -1) return clock(at);
  if (away > -7) return at.toLocaleDateString(undefined, { weekday: 'short' });
  const year = at.getFullYear() === new Date(now).getFullYear() ? undefined : 'numeric';
  return at.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year });
}

export function timeLeft(ms: number): string {
  if (ms <= 0) return 'Expired';
  return ms < 60000 ? 'Expires in under a minute' : `Expires in ${Math.floor(ms / 60000)} min`;
}

/** The sentence that asks the assistant to change a scheduled job, from the job as it describes itself. */
export function jobRequest(verb: 'Cancel' | 'Pause' | 'Resume', say: string): string {
  const found = /^(Reminder|Check|Report|Summary): (.*?) \u2014 /.exec(say);
  if (!found) return `${verb} the reminder: ${say}`;
  return `${verb} the ${found[1] === 'Report' ? 'summary' : found[1].toLowerCase()}: ${found[2]}`;
}
