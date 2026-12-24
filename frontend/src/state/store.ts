// Presentation state only. Conversations, memory, tasks and approvals are the daemon's; this holds what is on screen.
import type { TurnEvent, TurnRecord, Citation } from '../ipc/contract.ts';

export type Panel = '' | 'conversation' | 'history' | 'library' | 'activity' | 'settings' | 'evidence';
export interface Turn {
  requestId: string; question: string; answer: string; status: string; stages: string[];
  citations: Citation[]; taskId: string | null; grounding: string; done: boolean; outcome: string | null;
}
/** A document the next question is limited to. */
export interface Chosen { id: string; name: string }
export const MAX_CHOSEN = 50; // the daemon takes no more

export interface State {
  selected: Chosen[];
  conversation: string | null; turns: Turn[]; busy: string | null; panel: Panel; wide: boolean;
  interrupted: boolean; evidence: { taskId: string; chunkId: string } | null;
}
export const initial: State = { selected: [], conversation: null, turns: [], busy: null, panel: '', wide: false, interrupted: false, evidence: null };

export type Action =
  | { type: 'asked'; requestId: string; question: string }
  | { type: 'event'; requestId: string; event: TurnEvent }
  | { type: 'failed'; requestId: string; message: string }
  | { type: 'cancelled'; requestId: string }
  | { type: 'loaded'; conversation: string | null; turns: TurnRecord[] }
  | { type: 'panel'; panel: Panel }
  | { type: 'wide' }
  | { type: 'evidence'; taskId: string; chunkId: string }
  | { type: 'rested' }
  | { type: 'choose'; document: Chosen }
  | { type: 'unchoose' }
  /** The library as it is now: a chosen document that is no longer in it is dropped. */
  | { type: 'library'; ids: string[] };

const TOOLS: Record<string, string> = { ask_documents: 'Reading documents', read_mail: 'Reading mail', search_mail: 'Searching mail', open_page: 'Opening the page' };
const PHASES: Record<string, string> = {
  retrieving: 'Retrieving passages', reading: 'Reading the documents', answering: 'Writing the answer', validating: 'Checking citations',
  loading_inbox: 'Loading the inbox page', opening_thread: 'Following the link', checking_page: 'Checking the page',
};

export function stageFor(event: TurnEvent): string | null {
  switch (event.event) {
    case 'turn_accepted': return 'Accepted';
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
  complete: 'Complete.', partial: 'Partial answer: not every check passed, so do not rely on it as final.',
  clarification_required: 'Not answered: I need more from you.', insufficient_evidence: 'Not answered: the evidence did not support an answer.',
  unsupported_operation: 'Not done: that operation is not supported, so nothing was calculated.', authorization_failure: 'Refused: not permitted.',
  cancelled: 'Cancelled.', infrastructure_failure: 'Not completed: the engine failed.',
};

/** The label for a finished turn. A turn that was not answered can never read as complete, whatever outcome arrived with it. */
export function statusLabel(t: Pick<Turn, 'status' | 'outcome' | 'grounding' | 'done'>): string {
  if (!t.done) return '';
  const o = t.outcome ?? '';
  if (t.status !== 'answered') return o && o !== 'complete' && o !== 'partial' && OUTCOME_WORDS[o] ? OUTCOME_WORDS[o] : (STATUS_WORDS[t.status] || 'Not completed.');
  if (o && OUTCOME_WORDS[o]) return o === 'complete' && t.grounding === 'model' ? '' : OUTCOME_WORDS[o];
  // An answered turn with no recorded status (an older record) is not vouched for.
  return t.grounding === 'documents' || t.grounding === 'computed' ? 'Status not recorded.' : '';
}

export function shownTurn(t: TurnRecord): Turn {
  const answer = t.revoked ? 'This answer was removed because its source was removed or changed.' : t.answer;
  return {
    requestId: t.request_id, question: t.original, answer: tidy(answer ?? ''), status: t.status, stages: [],
    citations: t.revoked ? [] : t.citations ?? [], taskId: t.action?.task_id ?? null, done: true,
    // A withdrawn answer keeps no verdict: "partial" or "complete" would describe text that is no longer there.
    grounding: t.revoked ? '' : t.grounding, outcome: t.revoked ? null : t.outcome ?? null,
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
      const turn: Turn = { requestId: action.requestId, question: action.question, answer: '', status: 'running', stages: [], citations: [], taskId: null, grounding: '', done: false, outcome: null };
      // Whatever panel was open, the question and its answer are what the person wants to see now.
      return { ...state, turns: [...state.turns, turn], busy: action.requestId, panel: 'conversation', interrupted: false };
    }
    case 'event': {
      const e = action.event;
      // A turn already settled here (cancelled, say) is not brought back by a late event.
      const turn = state.turns.find(t => t.requestId === action.requestId);
      if (!turn || turn.done) return state;
      if (e.event === 'result') {
        const next = update(state, action.requestId, t => ({ ...shownTurn(e.turn), requestId: t.requestId, question: t.question, stages: t.stages }));
        return { ...next, busy: state.busy === action.requestId ? null : state.busy, conversation: e.conversation_id ?? state.conversation };
      }
      if (e.event === 'error') return reduce(state, { type: 'failed', requestId: action.requestId, message: e.error?.message ?? 'Failed.' });
      const stage = stageFor(e);
      const conversation = e.event === 'turn_accepted' ? e.conversation_id ?? state.conversation : state.conversation;
      const next = stage ? update(state, action.requestId, t => (t.stages.at(-1) === stage ? t : { ...t, stages: [...t.stages, stage] })) : state;
      return { ...next, conversation };
    }
    case 'failed': {
      const turn = state.turns.find(t => t.requestId === action.requestId);
      if (!turn || turn.done) return state;
      const next = update(state, action.requestId, t => ({ ...t, status: 'failed', outcome: 'infrastructure_failure', answer: action.message, done: true }));
      return { ...next, busy: state.busy === action.requestId ? null : state.busy };
    }
    case 'cancelled': {
      const next = update(state, action.requestId, t => (t.done ? t : { ...t, status: 'cancelled', outcome: 'cancelled', done: true }));
      return { ...next, busy: state.busy === action.requestId ? null : state.busy, interrupted: true };
    }
    case 'loaded':
      return { ...state, conversation: action.conversation, turns: action.turns.map(shownTurn), busy: null, evidence: null };
    case 'panel':
      return { ...state, panel: action.panel, wide: action.panel ? state.wide : false };
    case 'wide':
      return { ...state, wide: !state.wide };
    case 'evidence':
      return { ...state, panel: 'evidence', evidence: { taskId: action.taskId, chunkId: action.chunkId } };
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

export type OrbState = 'idle' | 'listening' | 'thinking' | 'speaking' | 'interrupted' | 'unavailable';

/** `voice` is what the voice program is doing (state/voice.ts), or null when it is idle or not running. */
export function orbState(ready: boolean, state: State, voice: 'listening' | 'speaking' | null): OrbState {
  if (!ready) return 'unavailable';
  if (state.interrupted) return 'interrupted';
  if (voice) return voice;
  return state.busy ? 'thinking' : 'idle';
}
