// What the desk says about an answer: how it is known, whether it is a failure and what to do then, and where the answer
// can be found in a cited passage. Pure, so it can be tested without a window. Nothing here claims a check the service
// did not report.
import type { Turn } from './store.ts';

export const UNVERIFIED_LABEL = 'Calculated by the AI, not verified';
export const isUnverified = (t: Pick<Turn, 'outcome' | 'grounding'>) => t.outcome === 'unverified_calculation' || t.grounding === 'unverified';

export type Tone = 'ok' | 'plain' | 'caution' | 'bad';
export interface Stamp { tone: Tone; text: string }
type Stamped = Pick<Turn, 'done' | 'status' | 'outcome' | 'grounding' | 'citations' | 'settled'>;

const NOT_ANSWERED: Record<string, Stamp> = {
  abstained: { tone: 'caution', text: 'Not answered' }, needs_clarification: { tone: 'caution', text: 'Waiting for your reply' },
  cancelled: { tone: 'plain', text: 'Stopped' }, superseded: { tone: 'plain', text: 'Replaced by a newer request' },
  denied: { tone: 'bad', text: 'Not permitted' }, busy: { tone: 'caution', text: 'Not run' },
  budget_exhausted: { tone: 'caution', text: 'Not run' }, failed: { tone: 'bad', text: 'Not completed' }, running: { tone: 'caution', text: 'Still running' },
};
const OUTCOMES: Record<string, Stamp> = {
  partial: { tone: 'caution', text: 'Partly checked' }, clarification_required: NOT_ANSWERED.needs_clarification,
  insufficient_evidence: NOT_ANSWERED.abstained, unsupported_operation: { tone: 'caution', text: 'Not done' },
  authorization_failure: NOT_ANSWERED.denied, cancelled: NOT_ANSWERED.cancelled, infrastructure_failure: NOT_ANSWERED.failed,
};

export function stampFor(t: Stamped): Stamp | null {
  // A settled request for a change asks nothing any more, so nothing is said to be waited for.
  if (!t.done || t.settled) return null;
  if (isUnverified(t)) return { tone: 'caution', text: 'AI estimate, check it' };
  if (t.status !== 'answered') return (t.outcome && t.outcome !== 'partial' ? OUTCOMES[t.outcome] : undefined) ?? NOT_ANSWERED[t.status] ?? NOT_ANSWERED.failed;
  if (t.outcome && t.outcome !== 'complete') return OUTCOMES[t.outcome] ?? { tone: 'caution', text: 'Not verified' };
  const checked = t.outcome === 'complete';
  switch (t.grounding) {
    case 'documents':
    case 'computed':
      if (!checked) return { tone: 'caution', text: 'Check not recorded' };
      if (t.citations.some(c => c.note)) return { tone: 'caution', text: 'The file has changed since' };
      if (t.grounding === 'computed') return { tone: 'ok', text: 'Worked out from your rows' };
      return t.citations.length === 0 ? { tone: 'plain', text: 'No passage attached' }
        : { tone: 'ok', text: new Set(t.citations.map(c => c.source_display_name)).size === 1 ? 'Found in your file' : 'Found in your files' };
    case 'web': return { tone: 'plain', text: 'From the web, not your files' };
    case 'email': return { tone: 'plain', text: 'From your mail' };
    case 'model': return { tone: 'caution', text: 'General answer, not checked' };
    case 'memory': return { tone: 'plain', text: 'From what you told Kivon' };
    case 'library': return { tone: 'plain', text: 'From your library list' };
    default: return null;
  }
}

export type Step = 'retry' | 'edit' | 'reply' | 'library';
/** A turn that did not go as asked: what happened, what did not happen, and what can be done. */
export interface Trouble { title: string; didNot: string; steps: Step[] }
type Troubled = Stamped & { abstentionReason?: string | null; violations?: string[] };

export function troubleFor(t: Troubled): Trouble | null {
  if (!t.done || t.settled || isUnverified(t)) return null;
  const o = t.outcome ?? '';
  if (t.status === 'cancelled' || o === 'cancelled') return { title: 'Stopped', didNot: 'No answer was given.', steps: ['retry', 'edit'] };
  if (t.status === 'denied' || o === 'authorization_failure') return { title: 'Not permitted', didNot: 'It was not done.', steps: ['edit'] };
  if (t.status === 'busy') return { title: 'Kivon was busy', didNot: 'Your question was not run.', steps: ['retry'] };
  if (t.status === 'budget_exhausted') return { title: 'Model allowance used up', didNot: 'Your question was not run.', steps: ['edit'] };
  if (t.status === 'failed' || o === 'infrastructure_failure') return { title: 'Could not complete the question', didNot: 'No answer was given.', steps: ['retry', 'edit'] };
  if (o === 'unsupported_operation') return { title: 'Operation not supported', didNot: 'Nothing was calculated.', steps: ['edit'] };
  if (t.status === 'needs_clarification' || o === 'clarification_required') return { title: 'Clarification needed', didNot: 'Nothing is answered until you reply.', steps: ['reply'] };
  if (t.violations?.includes('source_conflict')) return { title: 'Your documents disagree', didNot: 'Kivon has not decided which one is right.', steps: ['edit'] };
  if (t.status === 'abstained' || o === 'insufficient_evidence') {
    return t.abstentionReason === 'NO_EVIDENCE'
      ? { title: 'Not found in your documents', didNot: 'No answer was given, and nothing was guessed.', steps: ['library', 'edit'] }
      : { title: 'Not enough evidence to answer', didNot: t.citations?.length ? 'No answer was given. Judge the passages yourself.' : 'No answer was given.', steps: ['edit'] };
  }
  return null;
}

/** The words to tie to the source by a line. A worked-out answer has none: its figure is not printed there. */
export const threadFor = (t: Pick<Turn, 'grounding'>, quote: string) => (t.grounding === 'computed' ? '' : quote);

export interface Span { from: number; to: number }
export interface Found {
  /** The sentences of the passage to highlight. */
  spans: Span[];
  /** The words of the answer to underline and tie to the highlight, exactly as written there. Empty unless there is one
   *  sentence only: with several, nothing says which of them answers, so no thread is drawn. */
  quote: string;
}

const NUMBER_WORDS = 'one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety';
const RUN = 5;
const FIGURE = /(?<![\p{L}\p{N}.,])(?:[£$€₹][ \t]?)?\d+(?:[,.]\d+)*%?(?![\p{L}\p{N}])/gu;

interface Figure { text: string; at: number; value: string; unit: string; money: string; percent: boolean; minus: boolean; next: string }

const CURRENCY: Record<string, string> = { '£': 'gbp', '$': 'usd', '€': 'eur', '₹': 'inr', gbp: 'gbp', usd: 'usd', eur: 'eur', inr: 'inr', rs: 'inr', pound: 'gbp', dollar: 'usd', euro: 'eur', rupee: 'inr' };
const MEASURE = /^(second|minute|hour|day|week|month|year|tonne|ton|kg|g|lb|mm|cm|m|metre|meter|km|mile|litre|liter|unit|item|piece|time|copie|copy|people|person|page|visit|seat|bag|box|boxe|pack)s?$/;
/** What a figure counts, as far as the words beside it say: a currency, a percentage, a measure, or nothing. */
function unitOf(symbol: string, before: string, next: string, percent: boolean): string {
  if (percent) return '%';
  const code = /\b(gbp|usd|eur|inr|rs\.?)\s*$/i.exec(before)?.[1].replace('.', '').toLowerCase();
  const word = next.replace(/s$/, '');
  return CURRENCY[symbol] ?? CURRENCY[code ?? ''] ?? CURRENCY[next] ?? CURRENCY[word] ?? (MEASURE.test(next) ? word : '');
}
function figures(text: string): Figure[] {
  return [...text.matchAll(FIGURE)].map(m => {
    const rest = text.slice(m.index + m[0].length);
    const money = /^[£$€₹]/.test(m[0]) ? m[0][0] : '';
    const percent = m[0].endsWith('%') || /^\s*(percent|per cent)\b/i.test(rest);
    const next = (/^[\s-]*(\p{L}+)/u.exec(rest)?.[1] ?? '').toLowerCase();
    return {
      text: m[0], at: m.index, value: m[0].replace(/[^\d.]/g, ''), money, percent, next,
      unit: unitOf(money, text.slice(Math.max(0, m.index - 6), m.index), next, percent),
      minus: /(^|\s)[-−]$/.test(text.slice(0, m.index)),
    };
  });
}
// A single digit is found everywhere (a house number, a clause): it counts only as an amount of the same thing.
const UNITS = /^(day|week|month|year|hour|minute|pound|dollar|euro|rupee|percent|per|time|copie|copy|people|person|unit|item)s?$/;
// Units must agree. Only an amount of money may meet a bare figure, as one in a column of a table is.
const money = (unit: string) => Object.values(CURRENCY).includes(unit);
const agree = (a: string, b: string) => a === b || (!a && money(b)) || (!b && money(a));
const same = (a: Figure, b: Figure) =>
  a.value === b.value && a.percent === b.percent && a.minus === b.minus && agree(a.unit, b.unit)
  && (a.value.length > 1 || a.money !== '' || a.percent || (UNITS.test(a.next) && a.next === b.next));

interface Word { word: string; from: number; to: number }
const words = (text: string): Word[] => [...text.matchAll(/[\p{L}\p{N}]+(?:[,.’'][\p{L}\p{N}]+)*/gu)]
  .map(m => ({ word: m[0].toLowerCase(), from: m.index, to: m.index + m[0].length }));

/** The sentence, or line, of `text` around a position. */
function sentence(text: string, at: number, end: number): { from: number; to: number } {
  let from = 0, to = text.length;
  for (const m of text.matchAll(/[.!?]["”’)]?(?=\s)|\n/g)) {
    const stop = m.index + m[0].length;
    if (stop <= at) from = stop; else if (stop >= end) { to = stop; break; }
  }
  while (from < at && /\s/.test(text[from])) from++;
  while (to > end && /\s/.test(text[to - 1])) to--;
  return { from, to };
}

/** The answer without its own labels: the source names in brackets are not something to find in the source. */
const stated = (answer: string) => answer.replace(UNVERIFIED_LABEL, m => ' '.repeat(m.length)).replace(/\[[^\]\n]*\]/g, m => ' '.repeat(m.length));

const MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december'];
const MONTH = `(?:${MONTHS.join('|')})`;
const DATE = new RegExp(`\\b(?:(\\d{1,2})(?:st|nd|rd|th)?(?: of)? (${MONTH})|(${MONTH}) (\\d{1,2})(?:st|nd|rd|th)?)\\b(?:,? (\\d{4})\\b)?`, 'gi');
interface Day { text: string; at: number; day: number; month: string; year: string }
const dates = (text: string): Day[] => [...text.matchAll(DATE)].map(m => ({
  text: m[0], at: m.index, day: Number(m[1] ?? m[4]), month: (m[2] ?? m[3]).toLowerCase(), year: m[5] ?? '',
}));
const sameDay = (a: Day, b: Day) => a.day === b.day && a.month === b.month && (!a.year || !b.year || a.year === b.year);
/** The figures that are not part of a date: "30 September" is never found in "30 days". */
const amounts = (text: string, days = dates(text)) => figures(text).filter(f => !days.some(d => f.at >= d.at && f.at < d.at + d.text.length));

/** Overlapping spans made one, in order. */
function joined(spans: Span[]): Span[] {
  const out: Span[] = [];
  for (const s of [...spans].sort((a, b) => a.from - b.from)) {
    const last = out.at(-1);
    if (last && s.from < last.to) last.to = Math.max(last.to, s.to); else out.push({ ...s });
  }
  return out;
}

/** Every sentence of the passage that holds something the answer says: a date or figure that was not already in the
 *  question, a number said in words with what it counts, or a run of five words. */
function supported(said: string, question: string, passage: string, answer: string): (Span & { quote: string })[] {
  const hits: (Span & { quote: string })[] = [];
  const hit = (quote: string, at: number, end: number) => hits.push({ quote, ...sentence(passage, at, end) });
  const askedDays = dates(question), days = dates(passage);
  for (const d of dates(said)) {
    if (askedDays.some(q => sameDay(d, q))) continue;
    for (const t of days) if (sameDay(d, t)) hit(d.text, t.at, t.at + t.text.length);
  }
  const asked = new Set(figures(question).map(f => f.value));
  const there = amounts(passage, days);
  for (const f of amounts(said)) {
    if (asked.has(f.value)) continue;
    for (const t of there) if (same(f, t)) hit(f.text, t.at, t.at + t.text.length);
  }
  const mine = words(said), theirs = words(passage);
  const counted = new RegExp(`^(${NUMBER_WORDS})$`);
  for (let i = 0; i + 1 < mine.length; i++) {
    if (!counted.test(mine[i].word)) continue;
    theirs.forEach((t, n) => {
      if (t.word === mine[i].word && theirs[n + 1]?.word === mine[i + 1].word) hit(said.slice(mine[i].from, mine[i + 1].to), t.from, theirs[n + 1].to);
    });
  }
  let row = new Array<number>(theirs.length + 1).fill(0);
  const runs: { length: number; i: number; j: number }[] = [];
  for (let i = 0; i < Math.min(mine.length, 200); i++) {
    const next = new Array<number>(theirs.length + 1).fill(0);
    for (let j = 0; j < theirs.length; j++) {
      if (mine[i].word !== theirs[j].word) continue;
      next[j + 1] = row[j] + 1;
      // Only the whole of a run counts, not each step on the way to it.
      const ends = i + 1 >= Math.min(mine.length, 200) || mine[i + 1].word !== theirs[j + 1]?.word;
      if (next[j + 1] >= RUN && ends) runs.push({ length: next[j + 1], i, j });
    }
    row = next;
  }
  for (const r of runs.sort((a, b) => b.length - a.length)) {
    const quote = answer.slice(mine[r.i - r.length + 1].from, mine[r.i].to);
    // A run that crosses a line or a label of the answer cannot be underlined; its sentence is still marked.
    hit(/[\n[\]]/.test(quote) ? '' : quote, theirs[r.j - r.length + 1].from, theirs[r.j].to);
  }
  return hits;
}

/** The passage's sentences the answer quoted. */
function quotedIn(lines: string[], passage: string): (Span & { quote: string })[] {
  const hits: (Span & { quote: string })[] = [];
  const plain = (text: string) => ` ${words(text).map(w => w.word).join(' ')} `;
  const all = plain(lines.join('\n'));
  let at = 0;
  while (at < passage.length) {
    const lead = /^\s*/.exec(passage.slice(at))![0].length;
    if (at + lead >= passage.length) break;
    const s = sentence(passage, at + lead, at + lead + 1);
    const text = passage.slice(s.from, s.to);
    // A whole sentence that was quoted, or a long enough piece of one.
    const line = lines.find(l => words(l).length >= 3 && (plain(text).includes(plain(l)) || plain(l).includes(plain(text))));
    if (words(text).length >= 3 && (all.includes(plain(text)) || (line && words(line).length >= RUN))) hits.push({ ...s, quote: line?.trim() ?? '' });
    at = Math.max(s.to, at + lead + 1);
  }
  return hits;
}

/** What in the passage stands behind the answer, taken from the answer the service returned. Where the answer quotes
 *  its sources, the quoted sentences; otherwise the sentences holding what it says. Null when there is nothing. */
export function locate(answer: string, question: string, passage: string): Found | null {
  const lines = [...answer.matchAll(/^[ \t]*>[ \t]?(.*)$/gm)].map(m => m[1]);
  const hits = lines.length ? quotedIn(lines, passage) : supported(stated(answer), question, passage, answer);
  if (!hits.length) return null;
  const spans = joined(hits);
  // Several quoted sentences, here or in another source, do not say which one answers.
  const several = spans.length > 1 || lines.filter(l => /[.!?]["”’)]?\s*$/.test(l)).length > 1;
  return { spans, quote: several ? '' : hits.find(h => h.quote)?.quote ?? '' };
}

/** For a refusal, in two lines: what the service returned, and what it did not. Only for turns it declined to answer. */
export function findings(t: Troubled & { citations: { source_display_name: string }[] }): { found: string; missing: string } | null {
  if (!t.done || isUnverified(t) || !(t.status === 'abstained' || t.outcome === 'insufficient_evidence')) return null;
  if (t.outcome === 'unsupported_operation') return null;
  // With nothing relevant found, the headline already says all there is.
  if (t.abstentionReason === 'NO_EVIDENCE' && !t.citations.length) return null;
  const names = [...new Set(t.citations.map(c => c.source_display_name))];
  const passages = t.citations.length === 1 ? '1 related passage' : `${t.citations.length} related passages`;
  return {
    found: names.length ? `${passages}, from ${names.join(', ')}` : 'No passage was returned',
    missing: 'Support for an answer to this question',
  };
}
