import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Activity, Conversations, Status } from '../ipc/contract.ts';
import { initial, orbState, reduce, type Panel } from '../state/store.ts';
import { ActivityDrawer } from './ActivityDrawer.tsx';
import { ConversationComposer } from './ConversationComposer.tsx';
import { ConversationWorkspace } from './ConversationWorkspace.tsx';
import { EvidencePanel } from './EvidencePanel.tsx';
import { FloatingDock } from './FloatingDock.tsx';
import { ActivityIcon, CloseIcon, ExpandIcon, LibraryIcon, Plus, SettingsIcon } from './icons.tsx';
import { KivonPresence } from './KivonPresence.tsx';
import { LibraryPanel } from './LibraryPanel.tsx';
import { RecoveryState } from './RecoveryState.tsx';
import { useConfirmation } from './SecureConfirmationBridge.ts';
import { SettingsPanel, type Motion } from './SettingsPanel.tsx';

const TITLES: Record<Exclude<Panel, ''>, [string, string]> = {
  conversation: ['Conversation', 'With Kivon, on this computer'], history: ['Conversations', 'Saved on this computer'],
  library: ['Library', 'Your documents'], activity: ['Activity', 'Tasks, reminders and approvals'],
  settings: ['Settings', 'And diagnostics'], evidence: ['Source evidence', 'Source inspection'],
};

// The one preference this window keeps between starts. It is presentation only, so it stays in the web view's own storage.
const MOTION_KEY = 'docket.motion';
const savedMotion = (): Motion => {
  const value = localStorage.getItem(MOTION_KEY);
  return value === 'reduced' || value === 'low' || value === 'full' ? value : 'auto';
};

export function ApplicationShell() {
  const [state, dispatch] = useReducer(reduce, initial);
  const [status, setStatus] = useState<Status | null>(null);
  const [history, setHistory] = useState<Conversations | null>(null);
  const [activity, setActivity] = useState<Activity | null>(null);
  const [activityError, setActivityError] = useState('');
  const [motion, setMotion] = useState<Motion>(savedMotion);
  useEffect(() => { localStorage.setItem(MOTION_KEY, motion); }, [motion]);
  const [lowered, setLowered] = useState(false);
  const [systemReduced, setSystemReduced] = useState(() => matchMedia('(prefers-reduced-motion: reduce)').matches);
  const [suspended, setSuspended] = useState(document.hidden);
  const [voice, setVoice] = useState<'listening' | 'speaking' | null>(null);
  const [problem, setProblem] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const ready = status?.ready === true;
  const reduced = motion === 'reduced' || (motion === 'auto' && systemReduced);
  const low = motion === 'low' || (motion === 'auto' && lowered);

  const refreshActivity = useCallback(() => {
    bridge.activity().then(a => { setActivity(a); setActivityError(''); }, e => setActivityError(String(e)));
  }, []);
  const refreshHistory = useCallback(() => bridge.conversations().then(c => { setHistory(c); return c; }), []);
  const confirmation = useConfirmation(refreshActivity);

  // Readiness: poll quickly until the daemon answers, then slowly.
  useEffect(() => {
    let timer = 0, live = true;
    const check = async () => {
      let next: Status;
      try { next = await bridge.status(); } catch (e) { next = { ready: false, approvals: false, problem: String(e) }; }
      if (!live) return;
      setStatus(next);
      timer = window.setTimeout(check, next.ready ? 10000 : 800);
    };
    check();
    return () => { live = false; clearTimeout(timer); };
  }, []);

  // Once connected, take up the current conversation.
  useEffect(() => {
    if (!ready) return;
    refreshHistory()
      .then(async c => { if (c?.current) dispatch({ type: 'loaded', conversation: c.current, turns: (await bridge.openConversation(c.current)).turns }); })
      .catch(e => setProblem(String(e)));
  }, [ready, refreshHistory]);

  useEffect(() => {
    if (!ready) return;
    refreshActivity();
    const timer = window.setInterval(() => { if (!document.hidden) refreshActivity(); }, 4000);
    return () => clearInterval(timer);
  }, [ready, refreshActivity]);

  useEffect(() => {
    const visibility = () => setSuspended(document.hidden || !document.hasFocus());
    const query = matchMedia('(prefers-reduced-motion: reduce)');
    const preference = () => setSystemReduced(query.matches);
    // The one way voice states reach the orb. Nothing produces them yet except tests.
    const voiceState = (e: Event) => { const m = (e as CustomEvent).detail; setVoice(m === 'listening' || m === 'speaking' ? m : null); };
    document.addEventListener('visibilitychange', visibility);
    window.addEventListener('focus', visibility);
    window.addEventListener('blur', visibility);
    window.addEventListener('kivon-voice', voiceState);
    query.addEventListener('change', preference);
    return () => {
      document.removeEventListener('visibilitychange', visibility);
      window.removeEventListener('focus', visibility);
      window.removeEventListener('blur', visibility);
      window.removeEventListener('kivon-voice', voiceState);
      query.removeEventListener('change', preference);
    };
  }, []);

  useEffect(() => {
    if (!state.interrupted) return;
    const timer = window.setTimeout(() => dispatch({ type: 'rested' }), 1600);
    return () => clearTimeout(timer);
  }, [state.interrupted]);

  const send = async (question: string) => {
    const requestId = `ui-${crypto.randomUUID()}`;
    setProblem('');
    dispatch({ type: 'asked', requestId, question });
    try {
      await bridge.ask(question, state.conversation, requestId, event => dispatch({ type: 'event', requestId, event }));
    } catch (e) {
      dispatch({ type: 'failed', requestId, message: String(e) });
    }
    refreshActivity();
    refreshHistory().catch(() => {});
  };

  const stop = useCallback(() => {
    const requestId = state.busy;
    if (!requestId) return;
    dispatch({ type: 'cancelled', requestId });
    bridge.cancel(requestId).catch(e => setProblem(`Cancelling failed: ${e}`));
  }, [state.busy]);

  const open = (panel: Panel) => {
    if (panel === 'history') refreshHistory().catch(e => setProblem(String(e)));
    if (panel === 'activity') refreshActivity();
    dispatch({ type: 'panel', panel });
  };
  const toggle = (panel: Panel) => open(state.panel === panel ? '' : panel);

  const startNew = async () => {
    try {
      const c = await bridge.newConversation();
      setHistory(c);
      dispatch({ type: 'loaded', conversation: c.current, turns: [] });
      dispatch({ type: 'panel', panel: '' });
      input.current?.focus();
    } catch (e) { setProblem(String(e)); }
  };
  const select = async (id: string) => {
    try {
      dispatch({ type: 'loaded', conversation: id, turns: (await bridge.openConversation(id)).turns });
      open('conversation');
    } catch (e) { setProblem(String(e)); }
  };
  const remove = async (id: string) => {
    try {
      await bridge.deleteConversation(id);
      await refreshHistory();
      if (id === state.conversation) dispatch({ type: 'loaded', conversation: null, turns: [] });
    } catch (e) { setProblem(String(e)); }
  };

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { if (state.busy) stop(); else if (state.panel) dispatch({ type: 'panel', panel: '' }); }
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [state.busy, state.panel, stop]);

  const mode = orbState(ready, state, voice);
  const panelButton = (panel: Panel, label: string, icon: React.ReactNode) => (
    <button onClick={() => toggle(panel)} aria-label={label} title={label} aria-expanded={state.panel === panel}>{icon}<span>{label}</span></button>
  );
  const [title, meta] = state.panel ? TITLES[state.panel] : ['', ''];
  const mine = activity?.actions.actions.filter(a => a.conversation === state.conversation) ?? [];
  const asked = activity?.memory.proposals.filter(p => p.conversation === state.conversation) ?? [];
  const waiting = (activity?.memory.proposals.length ?? 0) + (activity?.actions.actions.filter(a => a.state === 'awaiting_approval').length ?? 0) + (activity?.memory.notices.length ?? 0);

  return (
    <div id="app" className={[mode, reduced && 'reduced', low && 'low', suspended && 'suspended'].filter(Boolean).join(' ')}>
      <header>
        <div className="brand"><div className="mark" />KIVON</div>
        <nav className="tools" aria-label="Primary">
          <button aria-label="New conversation" title="New conversation" onClick={startNew} disabled={!ready}><Plus /></button>
          <span className="local">{ready ? 'On-device' : 'Connecting'}</span>
          {panelButton('library', 'Library', <LibraryIcon />)}
          {panelButton('activity', waiting ? `Activity (${waiting})` : 'Activity', <ActivityIcon />)}
          <button onClick={() => toggle('settings')} aria-label="Settings" title="Settings" aria-expanded={state.panel === 'settings'}><SettingsIcon /></button>
        </nav>
      </header>
      <main className="workspace">
        <section className="center">
          <div className="stage">
            <KivonPresence mode={mode} reduced={reduced} suspended={suspended} low={low} onSlow={() => setLowered(true)} />
            <FloatingDock busy={state.busy !== null} onStop={stop} onType={() => input.current?.focus()} />
          </div>
          {!ready && status && <RecoveryState problem={status.problem ?? 'The assistant is not answering.'} />}
          {problem && <p className="small" role="alert">{problem}</p>}
          <ConversationComposer ref={input} disabled={!ready || state.busy !== null} onSend={send} onLibrary={() => toggle('library')} />
          <div className="suggest">
            {state.turns.length > 0 && state.panel !== 'conversation' && <button onClick={() => open('conversation')}>Show conversation</button>}
            <button onClick={() => open('history')} disabled={!ready}>Earlier conversations</button>
          </div>
        </section>
        <aside className={`drawer${state.panel ? ' open' : ''}${state.wide ? ' wide' : ''}`} aria-label="Contextual workspace" inert={!state.panel}>
          <div className="drawer-head">
            <div className="panel-title"><h2>{title}</h2><span className="small">{meta}</span></div>
            <button onClick={() => dispatch({ type: 'wide' })} aria-label={state.wide ? 'Compact workspace' : 'Expand workspace'} aria-pressed={state.wide} title="Expand or compact"><ExpandIcon /></button>
            <button onClick={() => dispatch({ type: 'panel', panel: '' })} aria-label="Close panel" title="Close panel"><CloseIcon /></button>
          </div>
          <div className="drawer-content" tabIndex={0}>
            {state.panel === 'conversation' && <ConversationWorkspace turns={state.turns} actions={mine} proposals={asked} confirmation={confirmation} onEvidence={(taskId, chunkId) => dispatch({ type: 'evidence', taskId, chunkId })} />}
            {state.panel === 'evidence' && state.evidence && <EvidencePanel {...state.evidence} onBack={() => open('conversation')} />}
            {state.panel === 'history' && history?.conversations.map(c => (
              <div className="item" key={c.id}>
                <button className="historyrow" onClick={() => select(c.id)} disabled={state.busy !== null}><strong>{c.title || 'New conversation'}</strong><small>{c.turns} turns{c.id === history.current ? ' · current' : ''}</small></button>
                <div className="buttons"><button className="secondary" onClick={() => remove(c.id)} disabled={state.busy !== null}>Delete</button></div>
              </div>
            ))}
            {state.panel === 'library' && <LibraryPanel />}
            {state.panel === 'activity' && <ActivityDrawer activity={activity} error={activityError} confirmation={confirmation} refresh={refreshActivity} />}
            {state.panel === 'settings' && <SettingsPanel status={status} motion={motion} onMotion={setMotion} lowered={lowered} />}
          </div>
        </aside>
      </main>
      <div className="banner">Experimental · test data only</div>
    </div>
  );
}
