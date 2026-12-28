// Presentation state only. Conversations, memory, tasks and approvals are the daemon's; this holds what is on screen.
import type { VoiceActivity } from './voice.ts';
import type { TurnEvent, TurnRecord, Citation } from '../ipc/contract.ts';

export type Panel = '' | 'conversation' | 'history' | 'library' | 'plugins' | 'activity' | 'settings' | 'voice' | 'evidence';
export interface Turn {
  requestId: string; question: string; answer: string; status: string; stages: string[];
  citations: Citation[]; taskId: string | null; grounding: string; done: boolean; outcome: string | null;
  details: string[];
  /** The reply as far as it has been written; unchecked, and empty once the turn is settled. */
  draft: string;
  lookupOff: boolean;
  /** Why it was not answered, or only partly: the engine's codes, used to choose what the window says. */
  abstentionReason?: string | null; violations?: string[];
  /** When it was asked, for the time beside it. */
  at?: number;
  /** Asked of Gmail alone, so that asking again asks the same place. */
  mail?: boolean;
  /** The documents it was limited to when asked in this window; absent for a turn read back from the service. */
  only?: string[];
  /** It asked to change something and that has since been agreed to, refused or has lapsed. */
  settled?: boolean;
}
/** A document the next question is limited to. */
export interface Chosen { id: string; name: string }
export const MAX_CHOSEN = 50; // the daemon takes no more

export interface State {
  selected: Chosen[];
  conversation: string | null; turns: Turn[]; busy: string | null; panel: Panel; wide: boolean;
  interrupted: boolean; evidence: { taskId: string; chunkId: string; chunks: string[] } | null;
}
export const initial: State = { selected: [], conversation: null, turns: [], busy: null, panel: '', wide: false, interrupted: false, evidence: null };

export type Action =
  | { type: 'asked'; requestId: string; question: string; mail?: boolean; only?: string[] }
  | { type: 'event'; requestId: string; event: TurnEvent }
  | { type: 'failed'; requestId: string; message: string }
  | { type: 'cancelled'; requestId: string }
  | { type: 'loaded'; conversation: string | null; turns: TurnRecord[] }
  | { type: 'panel'; panel: Panel }
  | { type: 'wide' }
  | { type: 'evidence'; taskId: string; chunkId: string; chunks?: string[] }
  | { type: 'rested' }
  | { type: 'stopped' }
  | { type: 'choose'; document: Chosen }
  | { type: 'unchoose' }
  /** The library as it is now: a chosen document that is no longer in it is dropped. */
  | { type: 'library'; ids: string[] };

const TOOLS: Record<string, string> = { ask_documents: 'Reading documents', read_mail: 'Reading mail', search_mail: 'Searching mail', open_page: 'Opening the page' };
const PHASES: Record<string, string> = {
  understanding: 'Working out what was asked', writing: 'Writing the reply',
  looking_up: 'Looking it up on the internet',
  retrieving: 'Retrieving passages', reading: 'Reading the documents', answering: 'Writing the answer', validating: 'Checking citations',
  loading_inbox: 'Loading the inbox page', opening_thread: 'Following the link', checking_page: 'Checking the page',
};

export function stageFor(event: TurnEvent): string | null {
  switch (event.event) {
    case 'turn_accepted': return 'Received';
    case 'resolving': return 'Working out what was asked';
    case 'action_started': return TOOLS[event.tool ?? ''] ?? 'Working';
    case 'phase': return PHASES[event.phase ?? ''] ?? null;
    default: return null;
  }
}

export const STATUS_WORDS: Record<string, string> = {
  answered: '', abstained: 'The evidence did not support an answer.', needs_clarification: 'Waiting for your reply.',
  cancelled: 'Cancelled.', superseded: 'Replaced by a newer request.', denied: 'Refused: not permitted.',
  busy: 'Not run: the engine was busy.', budget_exhausted: 'Not run: the model allowance is used up.', failed: 'Failed.', running: 'Still running.',
};

/** The closed answer status in words. Only `complete` is a plain success; every other status says what did not happen. */
export const OUTCOME_WORDS: Record<string, string> = {
  complete: '', partial: 'Partial answer: not every check passed, so do not rely on it as final.',
  clarification_required: 'Waiting for your reply.', insufficient_evidence: 'Not answered: the evidence did not support an answer.',
  unsupported_operation: 'Not done: that operation is not supported, so nothing was calculated.', authorization_failure: 'Refused: not permitted.',
  cancelled: 'Cancelled.', infrastructure_failure: 'Not completed: the engine failed.',
  unverified_calculation: 'Calculated by the AI, not verified. Check it against the files.',
};

/** The label for a finished turn. A turn that was not answered can never read as complete, whatever outcome arrived with it. */
export function statusLabel(t: Pick<Turn, 'status' | 'outcome' | 'grounding' | 'done' | 'settled'>): string {
  if (!t.done || t.settled) return '';
  const o = t.outcome ?? '';
  if (t.status !== 'answered') return o && o !== 'complete' && o !== 'partial' && OUTCOME_WORDS[o] ? OUTCOME_WORDS[o] : (STATUS_WORDS[t.status] || 'Not completed.');
  // Nothing is said under an answer that needs no caveat, so that a status line is worth reading.
  if (o && o in OUTCOME_WORDS) return OUTCOME_WORDS[o];
  // An answered turn with no recorded status (an older record) is not vouched for.
  return t.grounding === 'documents' || t.grounding === 'computed' ? 'Status not recorded.' : '';
}

// Codes of the engine in words. A code without words here is not shown.
const REASON_WORDS: Record<string, string> = {
  NO_EVIDENCE: 'Nothing relevant was found in the files searched.', SOURCE_UNAVAILABLE: 'A file it needed is not available.',
  INSUFFICIENT_SUPPORT: 'The passages found do not support an answer.', VERIFIER_UNAVAILABLE: 'The answer could not be checked.',
  PERMISSION_CHANGED: 'Access to a file changed while answering.', CONTEXT_BUDGET_EXCEEDED: 'There was too much to read in one question.',
  INVALID_DERIVATION: 'A calculation did not hold up.',
};
const CHECK_WORDS: Record<string, string> = {
  empty_answer: 'The model wrote no answer.', no_citations: 'The answer cited nothing.', unknown_citation: 'The answer cited a passage that was not read.',
  uncited_answer: 'The answer cited nothing.', citation_unknown: 'The answer cited a passage that was not read.',
  citation_irrelevant: 'A citation did not bear on its claim.', citation_unauthorized: 'A cited file can no longer be read.',
  numeric_unsupported: 'A figure was not found in the cited passages.', figure_withheld: 'A figure that could not be checked was left out.',
  claim_unsupported: 'A statement the passages do not support was left out.', prose_limited: 'Passages are quoted instead of a written answer.',
  source_conflict: 'The sources disagree.', unit_mismatch: 'A unit did not match the source.', sum_incomplete: 'A total may leave rows out.',
  ambiguous_referent: 'It is unclear which item was meant.', version_role_mismatch: 'The wrong version of a file may have been used.',
  audit_unavailable: 'The answer could not be checked.',
  claim_omitted: 'A statement that could not be checked was left out.', answer_incomplete: 'Not every part of the question was answered.',
  answer_truncated: 'The answer reached its length limit and may be cut off.',
  keyword_search_only: 'Only the words of the question were searched; search by meaning was unavailable.',
  rewrite_failed: 'The follow-up could not be reworded from the conversation, so it was searched as written.',
  visual_search_unavailable: 'Pictures of pages were not searched.',
};

export function detailsOf(t: Pick<TurnRecord, 'abstention_reason' | 'warning_codes' | 'citation_violations' | 'completeness'>): string[] {
  const out = [REASON_WORDS[t.abstention_reason ?? ''], ...[...(t.warning_codes ?? []), ...(t.citation_violations ?? [])].map(c => CHECK_WORDS[c])];
  for (const [status, lead] of [['incomplete', 'Not fully covered'], ['unverified', 'Coverage could not be confirmed for']]) {
    const names = (t.completeness?.documents ?? []).filter(d => d.status === status).map(d => d.name);
    if (names.length) out.push(`${lead}: ${names.join(', ')}.`);
  }
  return [...new Set(out.filter((line): line is string => !!line))];
}

/** The service has no part installed that could look anything up, so it is not offered. */
export function lookupUnavailable(about: Record<string, unknown> | null | undefined): boolean {
  const list = about?.capabilities;
  return Array.isArray(list) && list.some((c: { name?: unknown; state?: unknown }) => c?.name === 'Internet lookup' && c.state === 'unavailable');
}

/** Caveats about cited files as they are now, once per file. */
export const citationNotes = (citations: Citation[]) =>
  [...new Set(citations.filter(c => c.note).map(c => `${c.source_display_name}: ${c.note}`))];

export const MAIL_GONE = 'This answer came from your mail and is no longer kept. Mail answers are removed when Kivon restarts or Gmail is disconnected. Ask again to get it.';

export function shownTurn(t: TurnRecord): Turn {
  // Mail answers are not kept: the service erases them when it restarts and when Gmail is disconnected.
  const answer = t.revoked ? (t.path === 'mail' ? MAIL_GONE : 'This answer was removed because its source was removed or changed.') : t.answer;
  return {
    requestId: t.request_id, question: t.original, answer: tidy(answer ?? ''), status: t.status, stages: [],
    citations: t.revoked ? [] : t.citations ?? [], taskId: t.action?.task_id ?? null, done: true,
    // A withdrawn answer keeps no verdict: "partial" or "complete" would describe text that is no longer there.
    grounding: t.revoked ? '' : t.from_rows && t.grounding === 'documents' ? 'computed' : t.grounding, outcome: t.revoked ? null : t.outcome ?? null,
    details: t.revoked ? [] : detailsOf(t),
    abstentionReason: t.revoked ? null : t.abstention_reason ?? null, violations: t.revoked ? [] : t.citation_violations ?? [],
    draft: '', lookupOff: !t.revoked && t.lookup_off === true,
    at: t.at_ms, mail: t.path === 'mail', settled: t.settled === true,
  };
}

/** Chunk identifiers inside an answer are for the machine; the source name stays, once where several passages of one file
 *  are cited together. A heading marker carried into a quoted passage is not shown either. */
export const tidy = (answer: string) => answer
  .replace(/\s+#chk_[0-9a-f]+(?=[\],])/g, '')
  .replace(/(\[[^\]\n]+\])(?:[ \t]*\1)+/g, '$1')
  .replace(/^([ \t]*>[ \t]*)#{1,6}[ \t]+/gm, '$1');

/** Button names for the citations: several passages of one file are numbered so they can be told apart. */
export function citationNames(citations: Citation[]): string[] {
  const all = citations.map(c => c.source_display_name);
  return all.map((name, i) => (all.indexOf(name) === all.lastIndexOf(name) ? name : `${name} (${all.slice(0, i + 1).filter(n => n === name).length})`));
}

const update = (state: State, requestId: string, change: (t: Turn) => Turn): State =>
  ({ ...state, turns: state.turns.map(t => (t.requestId === requestId ? change(t) : t)) });

export function reduce(state: State, action: Action): State {
  switch (action.type) {
    case 'asked': {
      const turn: Turn = { requestId: action.requestId, question: action.question, answer: '', status: 'running', stages: [], citations: [], taskId: null, grounding: '', done: false, outcome: null, details: [], draft: '', lookupOff: false, at: Date.now(), mail: !!action.mail, only: action.only ?? [] };
      // Whatever panel was open, the question and its answer are what the person wants to see now.
      return { ...state, turns: [...state.turns, turn], busy: action.requestId, panel: 'conversation', interrupted: false };
    }
    case 'event': {
      const e = action.event;
      // A turn already settled here (cancelled, say) is not brought back by a late event.
      const turn = state.turns.find(t => t.requestId === action.requestId);
      if (!turn || turn.done) return state;
      if (e.event === 'result') {
        const next = update(state, action.requestId, t => ({ ...shownTurn(e.turn), requestId: t.requestId, question: t.question, stages: t.stages, only: t.only }));
        return { ...next, busy: state.busy === action.requestId ? null : state.busy, conversation: e.conversation_id ?? state.conversation };
      }
      if (e.event === 'error') return reduce(state, { type: 'failed', requestId: action.requestId, message: e.error?.message ?? 'Failed.' });
      if (e.event === 'draft') return update(state, action.requestId, t => ({ ...t, draft: tidy(e.text ?? '') }));
      const stage = stageFor(e);
      const conversation = e.event === 'turn_accepted' ? e.conversation_id ?? state.conversation : state.conversation;
      const next = stage ? update(state, action.requestId, t => (t.stages.at(-1) === stage ? t : { ...t, stages: [...t.stages, stage] })) : state;
      return { ...next, conversation };
    }
    case 'failed': {
      const turn = state.turns.find(t => t.requestId === action.requestId);
      if (!turn || turn.done) return state;
      const next = update(state, action.requestId, t => ({ ...t, status: 'failed', outcome: 'infrastructure_failure', answer: action.message, draft: '', done: true }));
      return { ...next, busy: state.busy === action.requestId ? null : state.busy };
    }
    case 'cancelled': {
      const next = update(state, action.requestId, t => (t.done ? t : { ...t, status: 'cancelled', outcome: 'cancelled', draft: '', done: true }));
      return { ...next, busy: state.busy === action.requestId ? null : state.busy, interrupted: true };
    }
    case 'loaded':
      // A choice of documents belongs to the conversation it was made in.
      return { ...state, conversation: action.conversation, turns: action.turns.map(shownTurn), busy: null, evidence: null, selected: action.conversation === state.conversation ? state.selected : [] };
    case 'panel':
      return { ...state, panel: action.panel, wide: action.panel ? state.wide : false };
    case 'wide':
      return { ...state, wide: !state.wide };
    case 'evidence':
      return { ...state, panel: 'evidence', evidence: { taskId: action.taskId, chunkId: action.chunkId, chunks: action.chunks ?? [action.chunkId] } };
    case 'stopped':
      return { ...state, interrupted: true };
    case 'rested':
      return { ...state, interrupted: false };
    case 'choose': {
      const { id } = action.document;
      if (state.selected.some(d => d.id === id)) return { ...state, selected: state.selected.filter(d => d.id !== id) };
      return state.selected.length >= MAX_CHOSEN ? state : { ...state, selected: [...state.selected, action.document] };
    }
    case 'unchoose':
      return { ...state, selected: [] };
    case 'library': {
      const selected = state.selected.filter(d => action.ids.includes(d.id));
      return selected.length === state.selected.length ? state : { ...state, selected };
    }
  }
}

export type OrbState = 'idle' | VoiceActivity | 'interrupted' | 'unavailable' | 'connecting' | 'starting';

/** `voice` is what the voice program is doing (state/voice.ts), or null when it is idle or not running. */
export function orbState(ready: boolean, state: State, voice: VoiceActivity | null): OrbState {
  if (!ready) return 'unavailable';
  if (state.interrupted) return 'interrupted';
  // A typed question being worked on is not hidden behind a microphone fault.
  if (voice && !(voice === 'error' && state.busy)) return voice;
  return state.busy ? 'thinking' : 'idle';
}
