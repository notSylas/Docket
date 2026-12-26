// What the desk says about an answer: how it is known, whether it is a failure and what to do then, and where the answer
// can be found in a cited passage. Pure, so it can be tested without a window. Nothing here claims a check the service
// did not report.
import type { Turn } from './store.ts';

export const UNVERIFIED_LABEL = 'Calculated by the AI, not verified';
export const isUnverified = (t: Pick<Turn, 'outcome' | 'grounding'>) => t.outcome === 'unverified_calculation' || t.grounding === 'unverified';

export type Tone = 'ok' | 'plain' | 'caution' | 'bad';
export interface Stamp { tone: Tone; text: string }
type Stamped = Pick<Turn, 'done' | 'status' | 'outcome' | 'grounding' | 'citations'>;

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
  if (!t.done) return null;
  if (isUnverified(t)) return { tone: 'caution', text: UNVERIFIED_LABEL };
  if (t.status !== 'answered') return (t.outcome && t.outcome !== 'partial' ? OUTCOMES[t.outcome] : undefined) ?? NOT_ANSWERED[t.status] ?? NOT_ANSWERED.failed;
  if (t.outcome && t.outcome !== 'complete') return OUTCOMES[t.outcome] ?? { tone: 'caution', text: 'Not verified' };
  const checked = t.outcome === 'complete';
  switch (t.grounding) {
    case 'documents':
    case 'computed':
      if (!checked) return { tone: 'caution', text: 'Check not recorded' };
      if (t.citations.some(c => c.note)) return { tone: 'caution', text: 'The file has changed since' };
      if (t.grounding === 'computed') return { tone: 'ok', text: 'Calculated by Kivon' };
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
  if (!t.done || isUnverified(t)) return null;
  const o = t.outcome ?? '';
  if (t.status === 'cancelled' || o === 'cancelled') return { title: 'Stopped.', didNot: 'No answer was given.', steps: ['retry', 'edit'] };
  if (t.status === 'denied' || o === 'authorization_failure') return { title: 'I’m not allowed to do that.', didNot: 'It was not done.', steps: ['edit'] };
  if (t.status === 'busy') return { title: 'Kivon was busy.', didNot: 'Your question was not run.', steps: ['retry'] };
  if (t.status === 'budget_exhausted') return { title: 'The model allowance is used up.', didNot: 'Your question was not run.', steps: ['edit'] };
  if (t.status === 'failed' || o === 'infrastructure_failure') return { title: 'I couldn’t finish that.', didNot: 'No answer was given.', steps: ['retry', 'edit'] };
  if (o === 'unsupported_operation') return { title: 'I can’t do that.', didNot: 'Nothing was calculated.', steps: ['edit'] };
  if (t.status === 'needs_clarification' || o === 'clarification_required') return { title: 'I need to know which you mean.', didNot: 'Nothing was answered yet.', steps: ['reply'] };
  if (t.violations?.includes('source_conflict')) return { title: 'Your files disagree.', didNot: 'I have not decided which one is right.', steps: ['edit'] };
  if (t.status === 'abstained' || o === 'insufficient_evidence') {
    return t.abstentionReason === 'NO_EVIDENCE'
      ? { title: 'I didn’t find that in your files.', didNot: 'I have not guessed.', steps: ['library', 'edit'] }
      : { title: 'I can’t back an answer up.', didNot: t.citations?.length ? 'No answer was given. Judge the passages yourself.' : 'No answer was given.', steps: ['edit'] };
  }
  return null;
}

export interface Found {
  /** The words of the answer, exactly as written there. */
  quote: string;
  /** Where the sentence holding the same words is, in the passage. */
  from: number; to: number;
}

const NUMBER_WORDS = 'one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety';
const RUN = 5;
const FIGURE = /(?<![\p{L}\p{N}.,])(?:[£$€₹][ \t]?)?\d+(?:[,.]\d+)*%?(?![\p{L}\p{N}])/gu;

interface Figure { text: string; at: number; value: string; money: string; percent: boolean; minus: boolean; next: string }
function figures(text: string): Figure[] {
  return [...text.matchAll(FIGURE)].map(m => {
    const rest = text.slice(m.index + m[0].length);
    return {
      text: m[0], at: m.index, value: m[0].replace(/[^\d.]/g, ''), money: /^[£$€₹]/.test(m[0]) ? m[0][0] : '',
      percent: m[0].endsWith('%') || /^\s*(percent|per cent)\b/i.test(rest),
      minus: /(^|\s)[-−]$/.test(text.slice(0, m.index)), next: (/^[\s-]*(\p{L}+)/u.exec(rest)?.[1] ?? '').toLowerCase(),
    };
  });
}
// A single digit is found everywhere (a house number, a clause): it counts only as an amount of the same thing.
const UNITS = /^(day|week|month|year|hour|minute|pound|dollar|euro|rupee|percent|per|time|copie|copy|people|person|unit|item)s?$/;
const same = (a: Figure, b: Figure) =>
  a.value === b.value && a.percent === b.percent && a.minus === b.minus && (!a.money || !b.money || a.money === b.money)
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

/** Words of the answer that the passage really holds: a figure that was not already in the question, a number said in
 *  words with what it counts, or a run of five words. Null when nothing of the kind is there. */
export function locate(answer: string, question: string, passage: string): Found | null {
  const said = stated(answer);
  const asked = new Set(figures(question).map(f => f.value));
  const there = figures(passage);
  for (const f of figures(said)) {
    if (asked.has(f.value)) continue;
    const hit = there.find(t => same(f, t));
    if (hit) return { quote: f.text, ...sentence(passage, hit.at, hit.at + hit.text.length) };
  }
  const mine = words(said), theirs = words(passage);
  const counted = new RegExp(`^(${NUMBER_WORDS})$`);
  for (let i = 0; i + 1 < mine.length; i++) {
    if (!counted.test(mine[i].word)) continue;
    const j = theirs.findIndex((t, n) => t.word === mine[i].word && theirs[n + 1]?.word === mine[i + 1].word);
    if (j >= 0) return { quote: said.slice(mine[i].from, mine[i + 1].to), ...sentence(passage, theirs[j].from, theirs[j + 1].to) };
  }
  let best = { length: 0, i: 0, j: 0 };
  let row = new Array<number>(theirs.length + 1).fill(0);
  for (let i = 0; i < Math.min(mine.length, 200); i++) {
    const next = new Array<number>(theirs.length + 1).fill(0);
    for (let j = 0; j < theirs.length; j++) {
      if (mine[i].word !== theirs[j].word) continue;
      next[j + 1] = row[j] + 1;
      if (next[j + 1] > best.length) best = { length: next[j + 1], i, j };
    }
    row = next;
  }
  if (best.length < RUN) return null;
  const quote = answer.slice(mine[best.i - best.length + 1].from, mine[best.i].to);
  // A run that crosses a line or a label of the answer cannot be underlined, so it is not used.
  if (/[\n[\]]/.test(quote)) return null;
  return { quote, ...sentence(passage, theirs[best.j - best.length + 1].from, theirs[best.j].to) };
}
