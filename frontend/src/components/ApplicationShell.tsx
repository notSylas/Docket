import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Activity, Conversations, Readiness, Status, VoiceCommand, VoiceState } from '../ipc/contract.ts';
import { earcon } from '../state/earcon.ts';
import { levels } from '../state/levels.ts';
import { initial, orbState, reduce, type Panel } from '../state/store.ts';
import { answeringProblem, micAction, NOT_RUNNING, voiceCaption, voiceMode } from '../state/voice.ts';
import { ActivityDrawer } from './ActivityDrawer.tsx';
import { Aurora } from './Aurora.tsx';
import { ConversationComposer, type Draft } from './ConversationComposer.tsx';
import { ConversationWorkspace } from './ConversationWorkspace.tsx';
import { EvidencePanel } from './EvidencePanel.tsx';
import { VoiceButtons, VoiceLines } from './FloatingDock.tsx';
import { CloseIcon, HistoryIcon, Plus, SettingsIcon, TrashIcon } from './icons.tsx';
import { KivonPresence } from './KivonPresence.tsx';
import { LibraryPanel } from './LibraryPanel.tsx';
import { ModelReadiness } from './ModelReadiness.tsx';
import { RecoveryState } from './RecoveryState.tsx';
import { useConfirmation } from './SecureConfirmationBridge.ts';
import { SettingsDialog, type Motion, type SettingsSection } from './SettingsPanel.tsx';
import { Tooltip } from './Tooltip.tsx';
import { VoiceSettings } from './VoiceSettings.tsx';

const TITLES: Record<Exclude<Panel, ''>, [string, string]> = {
  conversation: ['Conversation', 'With Kivon, on this computer'], history: ['Conversations', 'Saved on this computer'],
  library: ['Library', 'Your documents'], activity: ['Activity', 'Tasks, reminders and approvals'],
  settings: ['Settings', ''], voice: ['Settings', ''], evidence: ['Source evidence', 'Source inspection'],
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
  const [voice, setVoice] = useState<VoiceState>(NOT_RUNNING);
  const [voiceProblem, setVoiceProblem] = useState('');
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [readinessProblem, setReadinessProblem] = useState('');
  const [problem, setProblem] = useState('');
  // Speaking is the front door; the text box opens when asked for and stays as it was left.
  const [section, setSection] = useState<SettingsSection>('general');
  const [sounds, setSounds] = useState(() => localStorage.getItem('docket.sounds') !== 'no');
  useEffect(() => { localStorage.setItem('docket.sounds', sounds ? 'yes' : 'no'); }, [sounds]);
  // The microphone button was pressed before voice was running: start talking as soon as it is ready.
  const [wanted, setWanted] = useState(false);
  const [typing, setTyping] = useState(() => localStorage.getItem('docket.typing') === 'yes');
  const [draft, setDraft] = useState<Draft>({ text: '', add: false, n: 0 });
  useEffect(() => { localStorage.setItem('docket.typing', typing ? 'yes' : 'no'); if (typing) input.current?.focus(); }, [typing]);
  const write = useCallback((text: string, add = false) => {
    setTyping(true);
    if (text) setDraft(d => ({ text, add, n: d.n + 1 }));
    input.current?.focus();
  }, []);
  const input = useRef<HTMLInputElement>(null);
  const ready = status?.ready === true;
  const reduced = motion === 'reduced' || (motion === 'auto' && systemReduced);
  const low = motion === 'low' || (motion === 'auto' && lowered);

  const refreshActivity = useCallback(() => {
    bridge.activity().then(a => { setActivity(a); setActivityError(''); }, e => setActivityError(String(e)));
  }, []);
  const refreshHistory = useCallback(() => bridge.conversations().then(c => { setHistory(c); return c; }), []);
  const confirmation = useConfirmation(refreshActivity);
  // Each notice is announced once, by the desktop's own notification.
  const announced = useRef(new Set<string>());
  useEffect(() => {
    for (const n of activity?.memory.notices ?? []) {
      if (announced.current.has(n.id)) continue;
      announced.current.add(n.id);
      bridge.notify(n.text).catch(() => {}); // it stays listed under Activity either way
    }
  }, [activity]);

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
    // Also while hidden, less often: a reminder that is due must still be noticed.
    let beat = 0;
    const timer = window.setInterval(() => { if (!document.hidden || ++beat % 4 === 0) refreshActivity(); }, 4000);
    return () => clearInterval(timer);
  }, [ready, refreshActivity]);

  useEffect(() => {
    const visibility = () => setSuspended(document.hidden || !document.hasFocus());
    const query = matchMedia('(prefers-reduced-motion: reduce)');
    const preference = () => setSystemReduced(query.matches);
    document.addEventListener('visibilitychange', visibility);
    window.addEventListener('focus', visibility);
    window.addEventListener('blur', visibility);
    query.addEventListener('change', preference);
    return () => {
      document.removeEventListener('visibilitychange', visibility);
      window.removeEventListener('focus', visibility);
      window.removeEventListener('blur', visibility);
      query.removeEventListener('change', preference);
    };
  }, []);

  // The microphone indicator is read even while the window is not in use: it says whether the computer is listening.
  useEffect(() => {
    let timer = 0, live = true, shown = '';
    const read = async () => {
      let next: VoiceState;
      try { next = await bridge.voiceState(); } catch { next = NOT_RUNNING; }
      if (!live) return;
      // Levels change constantly and are drawn outside React; the window re-renders only when something else does.
      let rest = next;
      if (next.running) {
        const { level_db, output_db, ...others } = next;
        levels.in = level_db;
        levels.out = output_db;
        rest = { ...others, ...(level_db === undefined ? {} : { level_db: 0 }), ...(output_db === undefined ? {} : { output_db: 0 }) };
      }
      const key = JSON.stringify(rest);
      if (key !== shown) { shown = key; setVoice(rest); }
      // Quickly while there is a signal to follow, slowly otherwise.
      const live_signal = next.running && (next.level_db !== undefined || next.output_db !== undefined);
      timer = window.setTimeout(read, live_signal ? 70 : next.running || next.starting ? 250 : 2000);
    };
    read();
    return () => { live = false; clearTimeout(timer); };
  }, []);
  const tellVoice = useCallback((command: VoiceCommand) => {
    setVoiceProblem('');
    bridge.voiceCommand(command).catch(e => setVoiceProblem(String(e)));
  }, []);

  const checkModels = useCallback(() => {
    setReadiness(null);
    setReadinessProblem('');
    bridge.readiness().then(setReadiness, e => setReadinessProblem(String(e)));
  }, []);
  useEffect(() => { if (ready) checkModels(); }, [ready, checkModels]);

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
      await bridge.ask(question, state.conversation, requestId, state.selected.map(d => d.id), event => dispatch({ type: 'event', requestId, event }));
    } catch (e) {
      dispatch({ type: 'failed', requestId, message: String(e) });
    }
    refreshActivity();
    refreshHistory().catch(() => {});
  };

  const talking = voice.running && (voice.state === 'processing' || voice.state === 'speaking' || voice.phase === 'transcribing' || (voice.mode === 'ptt' && voice.state === 'activated'));
  const stop = useCallback(() => {
    if (talking) tellVoice('x');
    const requestId = state.busy;
    if (!requestId) return;
    dispatch({ type: 'cancelled', requestId });
    bridge.cancel(requestId).catch(e => setProblem(`Cancelling failed: ${e}`));
  }, [state.busy, talking, tellVoice]);

  const inLibrary = useCallback((ids: string[]) => dispatch({ type: 'library', ids }), []);
  // Answers that cited a removed document are withdrawn by the service; show the conversation as it now stands.
  const reload = async () => {
    refreshActivity();
    const id = state.conversation;
    if (!id) return;
    try { dispatch({ type: 'loaded', conversation: id, turns: (await bridge.openConversation(id)).turns }); } catch (e) { setProblem(String(e)); }
  };

  // A spoken request is put into the conversation by the voice program, not by this window: show it when it is taken, and
  // again when its answer is complete.
  const taken = voice.running && voice.heard?.outcome === 'taken' ? voice.heard.at : 0;
  const answering = voice.running && (voice.state === 'processing' || voice.state === 'speaking');
  const shownFor = useRef(0);
  const busy = useRef(state.busy);
  busy.current = state.busy;
  useEffect(() => {
    if (!taken || !ready || state.busy !== null) return;
    let live = true;
    const show = async () => {
      try {
        const c = await refreshHistory();
        const id = c?.current;
        if (!id) return;
        const { turns } = await bridge.openConversation(id);
        if (!live || busy.current !== null) return;
        dispatch({ type: 'loaded', conversation: id, turns });
        // Brought forward once, when it is said; finishing the reply does not pull the person back from where they went.
        if (shownFor.current !== taken) { shownFor.current = taken; dispatch({ type: 'panel', panel: 'conversation' }); }
        // The answer may be saved while it is still being read out: look again until it is there.
        if (turns.at(-1)?.status === 'running') timer = window.setTimeout(show, 800);
      } catch (e) { setProblem(String(e)); }
    };
    let timer = window.setTimeout(show, answering ? 600 : 100);
    return () => { live = false; clearTimeout(timer); };
  }, [taken, answering]);

  const [search, setSearch] = useState('');
  const [going, setGoing] = useState<{ id: string; title: string } | null>(null);
  const leaving = useRef(0);
  const forget = (id: string, title: string) => {
    if (going) { clearTimeout(leaving.current); void remove(going.id); }
    setGoing({ id, title });
    leaving.current = window.setTimeout(() => { setGoing(null); void remove(id); }, 6000);
  };
  const keep = () => { clearTimeout(leaving.current); setGoing(null); };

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
      if (typing) input.current?.focus();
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
      // A letter typed anywhere in the conversation starts a request with it.
      const at = e.target as HTMLElement;
      if ((state.panel === '' || state.panel === 'conversation') && e.key.length === 1 && e.key !== ' ' && !e.ctrlKey && !e.metaKey && !e.altKey && !at.closest('input,textarea,select')) { e.preventDefault(); write(e.key, true); }
      if (e.key === 'Escape') { setWanted(false); if (state.panel && state.panel !== 'conversation') dispatch({ type: 'panel', panel: '' }); else if (state.busy || talking) stop(); else if (state.panel) dispatch({ type: 'panel', panel: '' }); }
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [state.busy, state.panel, stop, talking, write]);

  const mode = orbState(ready, state, voiceMode(voice));
  const mic = micAction(voice);
  const partial = voice.running ? voice.partial ?? '' : '';
  // The state line appears under the last message: keep both in view when it does.
  const flow = useRef<HTMLDivElement>(null);
  
  // With no voice program the button starts one, in push-to-talk. If that cannot be done, the voice screen says why.
  const onMic = () => {
    if (mic) return tellVoice(mic.command);
    if (voice.running || voice.starting) return;
    setVoiceProblem('');
    setWanted(true);
    bridge.startVoice().catch(e => { setWanted(false); setVoiceProblem(String(e)); open('voice'); });
  };
  const missingModel = answeringProblem(readiness);
  // One press is enough: the request is opened once the program that was started for it answers.
  const voiceReady = voice.running && voice.mode === 'ptt' && voice.state === 'standby';
  const sawStarting = useRef(false);
  useEffect(() => {
    if (!wanted) { sawStarting.current = false; return; }
    if (!voice.running && voice.starting) sawStarting.current = true;
    if (voiceReady) { setWanted(false); tellVoice('ptt start'); return; }
    if (voice.running) return;
    // Only a failure of this attempt ends it: the last one's message is still there when the button is pressed.
    if (sawStarting.current && !voice.starting && voice.problem) { setWanted(false); return; }
    const timer = window.setTimeout(() => setWanted(false), 180000);
    return () => clearTimeout(timer);
  }, [wanted, voiceReady, voice.running, voice.running ? undefined : voice.problem, voice.running ? undefined : voice.starting, tellVoice]);
  const open_mic = mode === 'listening' || mode === 'hearing';
  const wasOpen = useRef(false);
  useEffect(() => {
    if (open_mic !== wasOpen.current && sounds) earcon(open_mic);
    wasOpen.current = open_mic;
  }, [open_mic, sounds]);
  const [said, setSaid] = useState('');
  const heardText = voice.running && voice.heard?.outcome === 'taken' ? voice.heard.text : '';
  useEffect(() => { if (partial) setSaid(partial); }, [partial]);
  useEffect(() => { if (heardText) setSaid(heardText); }, [heardText]);
  useEffect(() => { if (mode === 'listening' && !partial) setSaid(''); }, [mode]);
  const words = ['listening', 'hearing', 'transcribing', 'thinking', 'speaking'].includes(mode) && state.turns.at(-1)?.question !== said ? said : '';
  useEffect(() => { flow.current?.scrollTo({ top: flow.current.scrollHeight }); }, [mode, words]);
  const scope = state.selected.map(d => d.id).join('\n');
  useEffect(() => { bridge.voiceScope(scope ? scope.split('\n') : []).catch(e => setProblem(String(e))); }, [scope, voice.running]);
  // Turning the lookup on is the person's choice, made on the button that says where the question goes.
  const [lookup, setLookup] = useState<boolean | null>(null);
  useEffect(() => { if (ready) bridge.lookup(null).then(setLookup, () => setLookup(null)); }, [ready, state.panel]);
  const lookUp = (question: string) => bridge.lookup(true).then(on => { setLookup(on); return send(question); }).catch(e => setProblem(String(e)));
  // The conversation is the window itself; everything else is a page over it.
  const chat = state.panel === '' || state.panel === 'conversation';
  const tab = chat ? 0 : state.panel === 'library' ? 1 : state.panel === 'activity' ? 2 : -1;
  const [title, meta] = state.panel ? TITLES[state.panel] : ['', ''];
  // Settings is a window over the app; the voice part of it is where voice problems lead.
  const settings = state.panel === 'settings' || state.panel === 'voice';
  const showSection = (s: SettingsSection) => { if (s === 'voice') open('voice'); else { setSection(s); open('settings'); } };
  const mine = activity?.actions.actions.filter(a => a.conversation === state.conversation) ?? [];
  const asked = activity?.memory.proposals.filter(p => p.conversation === state.conversation) ?? [];
  const waiting = (activity?.memory.proposals.length ?? 0) + (activity?.actions.actions.filter(a => a.state === 'awaiting_approval').length ?? 0) + (activity?.memory.notices.length ?? 0);
  const chatting = state.turns.length > 0 || mine.length > 0 || asked.length > 0;

  return (
    <div id="app" className={[mode, reduced && 'reduced', low && 'low', suspended && 'suspended'].filter(Boolean).join(' ')}>
      <header inert={settings}>
        <div className="brand"><div className="mark" />KIVON</div>
        <nav className="tabs" aria-label="Primary" data-at={tab}>
          <i className="glide" aria-hidden="true" />
          <button onClick={() => open('')} aria-label="Chat" aria-current={chat ? 'page' : undefined}>Chat</button>
          <button onClick={() => toggle('library')} aria-label="Library" aria-expanded={state.panel === 'library'}>Library</button>
          <button onClick={() => toggle('activity')} aria-label={waiting ? `Activity (${waiting})` : 'Activity'} aria-expanded={state.panel === 'activity'}>Activity{waiting > 0 && <b className="badge">{waiting}</b>}</button>
        </nav>
        <div className="tools">
          <span className={`local${lookup ? ' online' : ''}`} tabIndex={0} data-tip={lookup ? 'Live questions are sent to search engines. Documents and mail are not.' : 'Nothing you ask leaves this computer.'}>{!ready ? 'Connecting' : lookup ? 'Internet on' : 'On-device'}</span>
          <button aria-label="New conversation" data-tip={state.busy !== null ? 'Stop the current answer first' : 'New conversation'} onClick={startNew} disabled={!ready || state.busy !== null}><Plus /></button>
          <button onClick={() => open('history')} aria-label="Earlier conversations" data-tip="Earlier conversations" aria-expanded={state.panel === 'history'} disabled={!ready}><HistoryIcon /></button>
          <button onClick={() => { setSection('general'); toggle('settings'); }} aria-label="Settings" data-tip="Settings" aria-expanded={settings}><SettingsIcon /></button>
        </div>
      </header>
      <main className="workspace" inert={settings}>
        <section className={`center ${chatting ? 'chatting' : 'fresh'}`} inert={!chat}>
          <Aurora mode={mode} reduced={reduced} suspended={suspended || !chat} low={low} onSlow={() => setLowered(true)} />
          <div className="flow" ref={flow}>
            <div className="hero">
              <KivonPresence mode={mode} partial={words} onSuggest={write} />
            </div>
            {voice.running && voice.asking && (
              <div className="asking" role="alertdialog" aria-label="Check what was heard">
                <p>Did you say this?</p>
                <strong>{voice.asking.proposed}</strong>
                <div className="buttons">
                  <button className="primary" onClick={() => tellVoice('1')}>Yes, send it</button>
                  {voice.asking.other && <button onClick={() => tellVoice('2')}>No: “{voice.asking.other}”</button>}
                  <button onClick={() => tellVoice('x')}>Discard</button>
                </div>
              </div>
            )}
            {!ready && status && <RecoveryState problem={status.problem ?? 'The assistant is not answering.'} />}
            {chatting && <div className="thread"><ConversationWorkspace turns={state.turns} actions={mine} proposals={asked} confirmation={confirmation} onRetry={send} onLookup={lookup === false ? lookUp : undefined} onEvidence={(taskId, chunkId) => dispatch({ type: 'evidence', taskId, chunkId })} /></div>}
          </div>
          <div className="deck">
            {problem && <p className="small" role="alert">{problem}</p>}
            {voiceProblem && state.panel !== 'voice' && <p className="small" role="alert">{voiceProblem}</p>}
            {missingModel && <p className="small" role="alert">{missingModel}</p>}
            {state.selected.length > 0 && (
              <p className="small scope" role="status">
                <span>Asking only about: {state.selected.map(d => d.name).join(', ')}</span>
                <button onClick={() => dispatch({ type: 'unchoose' })}>Search all documents</button>
              </p>
            )}
            <div className="write" hidden={!typing}>
              <ConversationComposer ref={input} draft={draft} disabled={!ready || state.busy !== null} onSend={send} onLibrary={() => toggle('library')} />
            </div>
            <VoiceButtons busy={state.busy !== null} talking={talking} typing={typing} onStop={stop} onType={() => setTyping(t => !t)} voice={voice} onMic={onMic} onMute={() => tellVoice('mode off')} />
            <VoiceLines voice={voice} />
          </div>
        </section>
        {state.panel && !chat && !settings && (
          <section className="page" key={state.panel} aria-label={title}>
            <div className="page-inner">
              <div className="drawer-head">
                <div className="panel-title"><h2>{title}</h2><span className="small">{meta}</span></div>
                <button onClick={() => dispatch({ type: 'panel', panel: '' })} aria-label="Close panel" data-tip="Back to chat (Esc)"><CloseIcon /></button>
              </div>
              <div className="drawer-content" tabIndex={0}>
            {state.panel === 'evidence' && state.evidence && <EvidencePanel {...state.evidence} onBack={() => open('conversation')} />}
            {state.panel === 'history' && history && <>
              <input className="search" type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search conversations" aria-label="Search conversations" />
              {history.conversations.filter(c => c.id !== going?.id && (c.title || 'New conversation').toLowerCase().includes(search.trim().toLowerCase())).map(c => (
                <div className="past" key={c.id}>
                  <button className="historyrow" onClick={() => select(c.id)} disabled={state.busy !== null}><strong>{c.title || 'New conversation'}</strong><small>{c.turns} {c.turns === 1 ? 'turn' : 'turns'}{c.id === history.current ? ' · current' : ''}</small></button>
                  <button onClick={() => forget(c.id, c.title || 'New conversation')} disabled={state.busy !== null} aria-label={`Delete ${c.title || 'New conversation'}`} data-tip="Delete"><TrashIcon /></button>
                </div>
              ))}
              {search && !history.conversations.some(c => c.title.toLowerCase().includes(search.trim().toLowerCase())) && <p className="empty">Nothing matches “{search}”.</p>}
              {going && <div className="undo" role="status"><span>Deleted “{going.title}”.</span><button onClick={keep}>Undo</button></div>}
            </>}
            {state.panel === 'library' && <LibraryPanel ready={ready} busy={state.busy !== null} selected={state.selected} onChoose={d => dispatch({ type: 'choose', document: d })} onList={inLibrary} onRemoved={reload} />}
            {state.panel === 'activity' && <ActivityDrawer activity={activity} error={activityError} confirmation={confirmation} refresh={refreshActivity} />}
              </div>
            </div>
          </section>
        )}
      </main>
      {settings && (
        <SettingsDialog section={state.panel === 'voice' ? 'voice' : section} onSection={showSection} onClose={() => dispatch({ type: 'panel', panel: '' })}
          status={status} motion={motion} onMotion={setMotion} lowered={lowered} sounds={sounds} onSounds={setSounds}
          voice={<VoiceSettings voice={voice} readiness={readiness} send={tellVoice} problem={voiceProblem} />}
          models={<ModelReadiness readiness={readiness} problem={readinessProblem} onCheck={checkModels} />} />
      )}
      <Tooltip />
      <div className="banner">Experimental · test data only</div>
    </div>
  );
}
