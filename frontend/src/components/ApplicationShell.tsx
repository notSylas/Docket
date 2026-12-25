import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Activity, Conversations, Readiness, Status } from '../ipc/contract.ts';
import { earcon } from '../state/earcon.ts';
import { initial, orbState, reduce, type Panel } from '../state/store.ts';
import { answeringProblem, voiceTrouble } from '../state/voice.ts';
import { ActivityDrawer } from './ActivityDrawer.tsx';
import { Aurora } from './Aurora.tsx';
import { ConversationComposer, type Draft } from './ConversationComposer.tsx';
import { ConversationWorkspace } from './ConversationWorkspace.tsx';
import { EvidencePanel } from './EvidencePanel.tsx';
import { VoiceButtons, VoiceLines } from './FloatingDock.tsx';
import { CloseIcon, ComposeIcon, InternetIcon, MicIcon, MuteIcon, SettingsIcon, TrashIcon } from './icons.tsx';
import { KivonPresence, type Suggestion } from './KivonPresence.tsx';
import { LibraryPanel } from './LibraryPanel.tsx';
import { ModelReadiness } from './ModelReadiness.tsx';
import { RecoveryState } from './RecoveryState.tsx';
import { useConfirmation } from './SecureConfirmationBridge.ts';
import { SettingsDialog, type Motion, type SettingsSection } from './SettingsPanel.tsx';
import { Toasts, useToasts } from './Toasts.tsx';
import { Tooltip } from './Tooltip.tsx';
import { ENDINGS, useImport } from './useImport.ts';
import { useVoice } from './useVoice.ts';
import { VoiceSettings } from './VoiceSettings.tsx';
import { Welcome } from './Welcome.tsx';

const TITLES: Record<Exclude<Panel, ''>, [string, string]> = {
  conversation: ['Conversation', 'With Kivon, on this computer'], history: ['Conversations', 'Saved on this computer'],
  library: ['Library', 'Your documents'], activity: ['Activity', 'Reminders, approvals and tasks'],
  settings: ['Settings', ''], voice: ['Settings', ''], evidence: ['Source', 'What the answer was taken from'],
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
  useEffect(() => { localStorage.setItem(MOTION_KEY, motion); setLowered(false); }, [motion]);
  const [lowered, setLowered] = useState(false);
  const [systemReduced, setSystemReduced] = useState(() => matchMedia('(prefers-reduced-motion: reduce)').matches);
  const [suspended, setSuspended] = useState(document.hidden);
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [readinessProblem, setReadinessProblem] = useState('');
  const [problem, setProblem] = useState('');
  const [welcomed, setWelcomed] = useState(() => localStorage.getItem('docket.welcomed') === 'yes');
  useEffect(() => { localStorage.setItem('docket.welcomed', welcomed ? 'yes' : 'no'); }, [welcomed]);
  const [section, setSection] = useState<SettingsSection>('general');
  const [sounds, setSounds] = useState(() => localStorage.getItem('docket.sounds') !== 'no');
  useEffect(() => { localStorage.setItem('docket.sounds', sounds ? 'yes' : 'no'); }, [sounds]);
  const [draft, setDraft] = useState<Draft>({ text: '', how: 'type', n: 0 });
  const write = useCallback((text: string, how: Draft['how']) => {
    setDraft(d => ({ text, how, n: d.n + 1 }));
    input.current?.focus();
  }, []);
  const input = useRef<HTMLTextAreaElement>(null);
  const { toasts, show, drop } = useToasts();
  const say = useCallback((text: string) => show({ id: text, text, ms: 8000 }), [show]);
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
  // A service that is still starting is not reported as broken at once.
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setWaited(true), 8000);
    return () => clearTimeout(timer);
  }, []);
  const connecting = !ready && !waited;

  useEffect(() => {
    if (!ready) return;
    refreshActivity();
    const timer = window.setInterval(() => { if (!document.hidden) refreshActivity(); }, 4000);
    return () => clearInterval(timer);
  }, [ready, refreshActivity]);

  useEffect(() => {
    // Only a hidden window stops moving: a visible one that lost focus must not look hung.
    const visibility = () => setSuspended(document.hidden);
    const query = matchMedia('(prefers-reduced-motion: reduce)');
    const preference = () => setSystemReduced(query.matches);
    document.addEventListener('visibilitychange', visibility);
    query.addEventListener('change', preference);
    return () => {
      document.removeEventListener('visibilitychange', visibility);
      query.removeEventListener('change', preference);
    };
  }, []);

  const panelNow = useRef(state.panel);
  panelNow.current = state.panel;
  const openVoiceSettings = useCallback(() => dispatch({ type: 'panel', panel: 'voice' }), []);
  const talk = useVoice({ ready, sounds, say, onStartFailed: openVoiceSettings });
  const { voice } = talk;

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

  const talking = voice.running && (voice.state === 'processing' || voice.state === 'speaking' || voice.state === 'activated' || voice.phase === 'transcribing');
  const stop = useCallback(() => {
    if (talking) { void talk.tell('x'); dispatch({ type: 'stopped' }); }
    const requestId = state.busy;
    if (!requestId) return;
    dispatch({ type: 'cancelled', requestId });
    bridge.cancel(requestId).catch(e => setProblem(`Stopping failed: ${e}`));
  }, [state.busy, talking, talk.tell]);

  const importing = useImport(end => {
    if (panelNow.current !== 'library') show({ id: 'import', text: ENDINGS[end.state] ?? 'Adding documents finished.', ms: 10000, action: { label: 'Show', run: () => dispatch({ type: 'panel', panel: 'library' }) } });
  });
  const inLibrary = useCallback((ids: string[]) => dispatch({ type: 'library', ids }), []);
  // Answers that cited a removed document are withdrawn by the service; show the conversation as it now stands.
  const reload = async () => {
    refreshActivity();
    const id = state.conversation;
    if (!id) return;
    try { dispatch({ type: 'loaded', conversation: id, turns: (await bridge.openConversation(id)).turns }); } catch (e) { setProblem(String(e)); }
  };

  // A spoken request is put into the conversation by the voice program, not by this window: show it when it is taken, and
  // again when its answer is complete. Someone who is on another page is told, not moved.
  const taken = voice.running && voice.heard?.outcome === 'taken' ? voice.heard.at : 0;
  const answering = voice.running && (voice.state === 'processing' || voice.state === 'speaking');
  const shownFor = useRef(0);
  const busy = useRef(state.busy);
  busy.current = state.busy;
  useEffect(() => {
    if (!taken || !ready || state.busy !== null) return;
    let live = true;
    const load = async () => {
      try {
        const c = await refreshHistory();
        const id = c?.current;
        if (!id) return;
        const { turns } = await bridge.openConversation(id);
        if (!live || busy.current !== null) return;
        dispatch({ type: 'loaded', conversation: id, turns });
        if (shownFor.current !== taken) {
          shownFor.current = taken;
          if (panelNow.current !== '' && panelNow.current !== 'conversation') show({ id: 'spoken', text: 'Your spoken question is in the chat.', ms: 8000, action: { label: 'Show', run: () => dispatch({ type: 'panel', panel: '' }) } });
        }
        // The answer may be saved while it is still being read out: look again until it is there.
        if (turns.at(-1)?.status === 'running') timer = window.setTimeout(load, 800);
      } catch (e) { setProblem(String(e)); }
    };
    let timer = window.setTimeout(load, answering ? 600 : 100);
    return () => { live = false; clearTimeout(timer); };
  }, [taken, answering, state.busy === null]);

  const [search, setSearch] = useState('');
  const [going, setGoing] = useState<string[]>([]);
  const settle = (id: string) => setGoing(all => all.filter(x => x !== id));
  const forget = (id: string, title: string) => {
    setGoing(all => [...all, id]);
    show({ id: `delete-${id}`, text: `Deleted “${title}”.`, ms: 8000, action: { label: 'Undo', run: () => settle(id) }, onExpire: () => { void remove(id).finally(() => settle(id)); } });
  };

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
      window.setTimeout(() => input.current?.focus(), 0);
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

  // A choice of zoom is kept: the text in this window is sized in pixels.
  const [zoom, setZoom] = useState(() => Number(localStorage.getItem('docket.zoom')) || 1);
  useEffect(() => { localStorage.setItem('docket.zoom', String(zoom)); }, [zoom]);

  const chat = state.panel === '' || state.panel === 'conversation';
  const settings = state.panel === 'settings' || state.panel === 'voice';

  // Space held in the chat, outside any control, talks; letting go sends.
  const holding = useRef(false);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const at = e.target as HTMLElement;
      const control = !!at.closest('input,textarea,select,button,summary,[role=switch]');
      if (e.ctrlKey || e.metaKey) {
        const k = e.key.toLowerCase();
        if (k === 'n') { e.preventDefault(); if (ready && state.busy === null) void startNew(); }
        else if (k === 'k') { e.preventDefault(); if (ready) open('history'); }
        else if (k === ',') { e.preventDefault(); setSection('general'); open('settings'); }
        else if (k === '=' || k === '+') { e.preventDefault(); setZoom(z => Math.min(1.5, Math.round((z + 0.1) * 10) / 10)); }
        else if (k === '-') { e.preventDefault(); setZoom(z => Math.max(0.9, Math.round((z - 0.1) * 10) / 10)); }
        else if (k === '0') { e.preventDefault(); setZoom(1); }
        return;
      }
      if (e.key === ' ' && chat && !control && !e.altKey) {
        e.preventDefault();
        if (!e.repeat && !talking) { holding.current = voice.running; talk.onMic(); }
        return;
      }
      // A letter typed anywhere in the conversation starts a request with it.
      if (chat && e.key.length === 1 && e.key !== ' ' && !e.altKey && !at.closest('input,textarea,select')) { e.preventDefault(); write(e.key, 'type'); }
      // Escape closes what is on top first; it stops the answer only when nothing is over the chat.
      if (e.key === 'Escape') { if (state.panel && state.panel !== 'conversation') dispatch({ type: 'panel', panel: '' }); else if (state.busy || talking) stop(); else if (state.panel) dispatch({ type: 'panel', panel: '' }); }
    };
    const up = (e: KeyboardEvent) => {
      if (e.key === ' ' && holding.current) { holding.current = false; void talk.tell('ptt end'); }
    };
    window.addEventListener('keydown', key);
    window.addEventListener('keyup', up);
    return () => { window.removeEventListener('keydown', key); window.removeEventListener('keyup', up); };
  });

  const starting = talk.starting || talk.since > 0;
  const base = orbState(ready, state, talk.activity);
  const mode = connecting ? 'connecting' : base === 'idle' && starting && !voice.running ? 'starting' : base;
  const partial = voice.running ? voice.partial ?? '' : '';
  const missingModel = answeringProblem(readiness);
  const [said, setSaid] = useState('');
  const heardText = voice.running && voice.heard?.outcome === 'taken' ? voice.heard.text : '';
  useEffect(() => { if (partial) setSaid(partial); }, [partial]);
  useEffect(() => { if (heardText) setSaid(heardText); }, [heardText]);
  useEffect(() => { if (mode === 'listening' && !partial) setSaid(''); }, [mode]);
  const words = ['listening', 'hearing', 'transcribing', 'thinking', 'speaking'].includes(mode) && state.turns.at(-1)?.question !== said ? said : '';

  // The chat follows new words only while the person is at the bottom of it.
  const flow = useRef<HTMLDivElement>(null);
  const [away, setAway] = useState(false);
  const stuck = useRef(true);
  const toEnd = () => { stuck.current = true; setAway(false); flow.current?.scrollTo({ top: flow.current.scrollHeight }); };
  const onScroll = () => {
    const el = flow.current!;
    stuck.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    setAway(!stuck.current);
  };
  // A new question, or another conversation, is always brought into view.
  useEffect(toEnd, [state.turns.length, state.conversation]);
  const lastTurn = state.turns.at(-1);
  useEffect(() => { if (stuck.current) flow.current?.scrollTo({ top: flow.current.scrollHeight }); }, [mode, words, lastTurn?.answer, lastTurn?.stages.length, activity, chat]);

  const scope = state.selected.map(d => d.id).join('\n');
  useEffect(() => { bridge.voiceScope(scope ? scope.split('\n') : []).catch(e => setProblem(String(e))); }, [scope, voice.running]);
  // Turning the lookup on is the person's choice, made where it says where the question goes.
  const [lookup, setLookup] = useState<boolean | null>(null);
  useEffect(() => { if (ready) bridge.lookup(null).then(setLookup, () => setLookup(null)); }, [ready, state.panel]);
  const lookUp = async (question: string, always: boolean) => {
    try {
      setLookup(await bridge.lookup(true));
      await send(question);
    } catch (e) { setProblem(String(e)); }
    // "Just this once" puts the setting back, however the question ended.
    if (!always) bridge.lookup(false).then(setLookup, e => setProblem(`Internet lookup could not be turned off again: ${e}`));
  };

  // What the documents suggest asking about.
  const [documents, setDocuments] = useState<string[]>([]);
  useEffect(() => {
    if (ready && chat) bridge.documents().then(d => setDocuments(d.documents.slice(0, 1).map(x => x.name)), () => {});
  }, [ready, chat]);
  const suggestions: Suggestion[] = [
    documents[0] ? { label: `Summarise ${documents[0].length > 30 ? `${documents[0].slice(0, 29)}…` : documents[0]}`, run: () => write(`Summarise ${documents[0]}`, 'suggest') }
      : { label: 'Add your first document', run: () => dispatch({ type: 'panel', panel: 'library' }) },
    { label: 'Remind me to stretch', run: () => write('Remind me to stretch in 30 minutes', 'suggest') },
    { label: 'What can you do?', run: () => write('What can you do?', 'suggest') },
  ];

  // Something that came due is shown wherever the person is; the desktop notification is sent by the window's shell.
  const known = useRef<Set<string> | null>(null);
  useEffect(() => {
    if (!activity) return;
    const notices = activity.memory.notices;
    const fresh = known.current === null ? [] : notices.filter(n => !known.current!.has(n.id));
    known.current = new Set(notices.map(n => n.id));
    for (const n of fresh) show({ id: `notice-${n.id}`, text: n.text, ms: 0, action: { label: 'Done', run: () => { bridge.dismissNotice(n.id).then(refreshActivity, e => setProblem(String(e))); } } });
    if (fresh.length && sounds) earcon('notice');
  }, [activity]);
  useEffect(() => { if (confirmation.note) show({ id: 'confirmation', text: confirmation.note.text, ms: 8000 }); }, [confirmation.note?.n]);

  // Focus goes into what was opened, and back to where it was when that closes.
  const heading = useRef<HTMLHeadingElement>(null);
  const returnTo = useRef<HTMLElement | null>(null);
  const over = state.panel && !chat ? state.panel : '';
  useEffect(() => {
    if (over) {
      if (!returnTo.current) returnTo.current = document.activeElement as HTMLElement | null;
      heading.current?.focus();
    } else if (returnTo.current) {
      if (returnTo.current.isConnected) returnTo.current.focus();
      returnTo.current = null;
    }
  }, [over]);

  // A voice failure is a notice with a way out, not a takeover of the screen.
  const [dismissed, setDismissed] = useState('');
  const broken = !voice.running && !voice.starting ? voice.problem ?? '' : '';
  const trouble = broken && broken !== dismissed ? voiceTrouble(broken) : null;
  const useDefaults = () => bridge.saveVoiceDevices(null, null).then(() => talk.start(), e => setProblem(String(e)));
  const failed = voice.running && voice.error?.code === 'turn_failed' ? voice.error.message : '';
  const live = voice.running && voice.mode !== 'off' && voice.state !== 'disabled' && (voice.mode !== 'ptt' || voice.state === 'activated');
  const mutedNow = voice.running && (voice.mode === 'off' || voice.state === 'disabled');

  // The conversation is the window itself; everything else is a page over it.
  const tab = chat ? 0 : state.panel === 'history' ? 1 : state.panel === 'library' ? 2 : state.panel === 'activity' ? 3 : -1;
  const [title, meta] = state.panel ? TITLES[state.panel] : ['', ''];
  const showSection = (s: SettingsSection) => { if (s === 'voice') open('voice'); else { setSection(s); open('settings'); } };
  const mine = activity?.actions.actions.filter(a => a.conversation === state.conversation) ?? [];
  const asked = activity?.memory.proposals.filter(p => p.conversation === state.conversation) ?? [];
  const waiting = (activity?.memory.proposals.length ?? 0) + (activity?.actions.actions.filter(a => a.state === 'awaiting_approval').length ?? 0) + (activity?.memory.notices.length ?? 0);
  const elsewhere = waiting - asked.length - mine.filter(a => a.state === 'awaiting_approval').length - (activity?.memory.notices.length ?? 0);
  const chatting = state.turns.length > 0 || mine.length > 0 || asked.length > 0;
  const listed = history?.conversations.filter(c => !going.includes(c.id) && (c.title || 'New conversation').toLowerCase().includes(search.trim().toLowerCase())) ?? [];

  return (
    <div id="app" style={zoom === 1 ? undefined : { zoom, height: `calc(100dvh / ${zoom})` }} className={[mode, reduced && 'reduced', low && 'low', suspended && 'suspended'].filter(Boolean).join(' ')}>
      <header inert={settings}>
        <div className="brand"><div className="mark" />KIVON</div>
        <nav className="tabs" aria-label="Primary" data-at={tab}>
          <i className="glide" aria-hidden="true" />
          <button onClick={() => open('')} aria-current={chat ? 'page' : undefined}>Chat</button>
          <button onClick={() => open('history')} aria-current={state.panel === 'history' ? 'page' : undefined} disabled={!ready} data-tip="Earlier conversations (Ctrl+K)">History</button>
          <button onClick={() => open('library')} aria-current={state.panel === 'library' ? 'page' : undefined}>Library</button>
          <button onClick={() => open('activity')} aria-label={waiting ? `Activity, ${waiting} waiting` : 'Activity'} aria-current={state.panel === 'activity' ? 'page' : undefined}>Activity{waiting > 0 && <b className="badge">{waiting}</b>}</button>
        </nav>
        <div className="tools">
          {(live || mutedNow) && (
            <button className={`chip mic${live ? ' live' : ''}`} onClick={talk.mute} data-tip={live ? 'The microphone is on. Press to mute.' : 'Press to unmute'}>
              {live ? <MicIcon /> : <MuteIcon />}<span>{mutedNow ? 'Muted' : voice.running && voice.mode === 'wake' ? 'Wake phrase' : voice.running && voice.mode === 'continuous' ? `${voice.continuous_remaining_s ?? ''}s` : 'Mic on'}</span>
            </button>
          )}
          {importing.running && (
            <button className="chip" onClick={() => open('library')} data-tip="Adding documents">
              <span className="working">Adding {importing.progress ? `${importing.progress.done}/${importing.progress.total}` : '…'}</span>
            </button>
          )}
          <button className={`chip net${lookup ? ' online' : ''}`} onClick={() => showSection('privacy')} data-tip={lookup ? 'Live questions are sent to search engines. Documents and mail are not.' : 'Internet lookup is off. Nothing you ask leaves this computer.'}>
            <InternetIcon /><span>{!ready ? 'Connecting' : lookup ? 'Internet on' : 'On-device'}</span>
          </button>
          <button aria-label="New conversation" data-tip={state.busy !== null ? 'Stop the current answer first' : 'New conversation (Ctrl+N)'} onClick={startNew} disabled={!ready || state.busy !== null}><ComposeIcon /></button>
          <button onClick={() => { setSection('general'); toggle('settings'); }} aria-label="Settings" data-tip="Settings (Ctrl+,)" aria-expanded={settings}><SettingsIcon /></button>
        </div>
      </header>
      <main className="workspace" inert={settings}>
        <section className={`center ${chatting ? 'chatting' : 'fresh'}`} inert={!chat}>
          <Aurora mode={mode} reduced={reduced} suspended={suspended || !chat} low={low} onSlow={() => setLowered(true)} />
          <div className="flow" ref={flow} onScroll={onScroll}>
            <div className="hero">
              <KivonPresence mode={mode} partial={words} suggestions={suggestions} since={mode === 'starting' ? talk.since : state.busy ? lastTurn?.at ?? 0 : 0} onCancelStart={talk.cancelStart} />
            </div>
            {voice.running && voice.asking && (
              <div className="asking" role="alertdialog" aria-label="Check what was heard">
                <p>Did you say this?</p>
                <strong>{voice.asking.proposed}</strong>
                <div className="buttons">
                  <button className="primary" onClick={() => talk.tell('1')}>Yes, send it</button>
                  {voice.asking.other && <button onClick={() => talk.tell('2')}>No: “{voice.asking.other}”</button>}
                  <button onClick={() => talk.tell('x')}>Discard</button>
                </div>
              </div>
            )}
            {ready && !welcomed && !chatting && <Welcome readiness={readiness} documents={documents.length > 0} onDocuments={() => open('library')} onVoice={() => open('voice')} onDone={() => setWelcomed(true)} />}
            {!ready && status && !connecting && <RecoveryState problem={status.problem ?? ''} />}
            {chatting && <div className="thread"><ConversationWorkspace turns={state.turns} actions={mine} proposals={asked} confirmation={confirmation} busy={state.busy !== null} onRetry={send} onEdit={q => write(q, 'add')} onLookup={lookup === false ? lookUp : undefined} onEvidence={(taskId, chunkId, chunks) => dispatch({ type: 'evidence', taskId, chunkId, chunks })} /></div>}
          </div>
          <div className="deck">
            {away && chatting && <button className="jump" onClick={toEnd}>Jump to latest</button>}
            {elsewhere > 0 && <div className="notice-line" role="status"><span>{elsewhere === 1 ? 'Something is waiting for your approval.' : `${elsewhere} things are waiting for your approval.`}</span><button onClick={() => open('activity')}>Review</button></div>}
            {problem && <div className="notice-line bad" role="alert"><span>{problem}</span><button onClick={() => setProblem('')} aria-label="Dismiss"><CloseIcon /></button></div>}
            {trouble && (
              <div className="notice-line bad" role="alert">
                <span>{trouble.text}<details><summary>Details</summary>{trouble.detail}</details></span>
                {trouble.deviceMissing && <button onClick={useDefaults}>Use the default devices</button>}
                <button onClick={() => { talk.start(); }}>Try again</button>
                <button onClick={() => setDismissed(broken)} aria-label="Dismiss"><CloseIcon /></button>
              </div>
            )}
            {failed && <div className="notice-line bad" role="alert"><span>Kivon could not answer what you said. Try again.<details><summary>Details</summary>{failed}</details></span></div>}
            {talk.problem && state.panel !== 'voice' && <div className="notice-line bad" role="alert"><span>{talk.problem}</span></div>}
            {missingModel && <div className="notice-line bad" role="alert"><span>{missingModel.text}<details><summary>Details</summary>{missingModel.detail}</details></span></div>}
            {state.selected.length > 0 && (
              <div className="scope">
                <details>
                  <summary>{state.selected.length === 1 ? `Only: ${state.selected[0].name}` : `Only ${state.selected.length} documents`}</summary>
                  <ul>{state.selected.map(d => <li key={d.id}><span>{d.name}</span><button onClick={() => dispatch({ type: 'choose', document: d })} aria-label={`Stop limiting to ${d.name}`}><CloseIcon /></button></li>)}</ul>
                </details>
                <button onClick={() => dispatch({ type: 'unchoose' })}>Search all documents</button>
              </div>
            )}
            <div className="write">
              <ConversationComposer ref={input} draft={draft} ready={ready} busy={state.busy !== null} onSend={send} onStop={stop} onLibrary={() => open('library')} />
            </div>
            <VoiceButtons stoppable={state.busy !== null || talking} voice={voice} pressed={talk.pressed} before={talk.before} onStop={stop} onMic={talk.onMic} onMute={talk.mute} />
            <VoiceLines voice={voice} reduced={reduced} />
          </div>
        </section>
        {state.panel && !chat && !settings && (
          <section className="page" key={state.panel} aria-label={title}>
            <div className="page-inner">
              <div className="drawer-head">
                <div className="panel-title"><h2 ref={heading} tabIndex={-1}>{title}</h2><span className="small">{meta}</span></div>
                <button onClick={() => dispatch({ type: 'panel', panel: '' })} aria-label="Close panel" data-tip="Back to chat (Esc)"><CloseIcon /></button>
              </div>
              <div className="drawer-content" tabIndex={0}>
            {state.panel === 'evidence' && state.evidence && <EvidencePanel {...state.evidence} onChunk={chunkId => dispatch({ type: 'evidence', taskId: state.evidence!.taskId, chunkId, chunks: state.evidence!.chunks })} onBack={() => open('conversation')} />}
            {state.panel === 'history' && history && <>
              <input className="search" type="search" autoFocus value={search} onChange={e => setSearch(e.target.value)} placeholder="Search conversations" aria-label="Search conversations" />
              {listed.map(c => (
                <div className="past" key={c.id}>
                  <button className="historyrow" onClick={() => select(c.id)} disabled={state.busy !== null}><strong>{c.title || 'New conversation'}</strong><small>{c.turns} {c.turns === 1 ? 'question' : 'questions'}{c.id === history.current ? ' · current' : ''}</small></button>
                  <button onClick={() => forget(c.id, c.title || 'New conversation')} disabled={state.busy !== null} aria-label={`Delete ${c.title || 'New conversation'}`} data-tip={state.busy !== null ? 'Stop the current answer first' : 'Delete'}><TrashIcon /></button>
                </div>
              ))}
              {search && !listed.length && <p className="empty">Nothing matches “{search}”.</p>}
            </>}
            {state.panel === 'library' && <LibraryPanel ready={ready} busy={state.busy !== null} selected={state.selected} onChoose={d => dispatch({ type: 'choose', document: d })} onList={inLibrary} onRemoved={reload} importing={importing} />}
            {state.panel === 'activity' && <ActivityDrawer activity={activity} error={activityError} confirmation={confirmation} refresh={refreshActivity} />}
              </div>
            </div>
          </section>
        )}
      </main>
      {settings && (
        <SettingsDialog section={state.panel === 'voice' ? 'voice' : section} onSection={showSection} onClose={() => dispatch({ type: 'panel', panel: '' })}
          status={status} motion={motion} onMotion={setMotion} lowered={lowered} systemReduced={systemReduced} zoom={zoom} onZoom={setZoom} sounds={sounds} onSounds={setSounds}
          onWelcome={() => { setWelcomed(false); dispatch({ type: 'panel', panel: '' }); }}
          voice={<VoiceSettings voice={voice} readiness={readiness} send={talk.choose} problem={talk.problem} kept={talk.kept} autostart={talk.autostart} onAutostart={talk.setAutostart} onStart={talk.start} />}
          models={<ModelReadiness readiness={readiness} problem={readinessProblem} onCheck={checkModels} />} />
      )}
      <Toasts toasts={toasts} drop={drop} />
      <Tooltip />
    </div>
  );
}
