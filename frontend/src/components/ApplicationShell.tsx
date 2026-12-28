import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Activity, Conversations, Readiness, Status } from '../ipc/contract.ts';
import { initial, lookupUnavailable, orbState, reduce, type Panel } from '../state/store.ts';
import { voiceTrouble } from '../state/voice.ts';
import { ActivityDrawer } from './ActivityDrawer.tsx';
import { ConversationComposer, type Draft } from './ConversationComposer.tsx';
import { Desk, PastQuestions } from './ConversationWorkspace.tsx';
import { EvidencePanel } from './EvidencePanel.tsx';
import { HistoryList } from './HistoryList.tsx';
import { VoiceButtons, VoiceLines } from './FloatingDock.tsx';
import { CloseIcon, InternetIcon, MicIcon, MuteIcon, PluginIcon } from './icons.tsx';
import { GmailLogo } from './GmailLogo.tsx';
import { Menu } from './Menu.tsx';
import { PluginsPanel } from './PluginsPanel.tsx';
import { useMail } from './useMail.ts';
import { KivonPresence, WORDS, type Suggestion } from './KivonPresence.tsx';
import { LibraryPanel } from './LibraryPanel.tsx';
import { ModelHelp } from './ModelHelp.tsx';
import { ModelReadiness } from './ModelReadiness.tsx';
import { RecoveryState } from './RecoveryState.tsx';
import { useConfirmation } from './SecureConfirmationBridge.ts';
import { SettingsDialog, type Motion, type SettingsSection } from './SettingsPanel.tsx';
import { Toasts, useToasts } from './Toasts.tsx';
import { Tooltip } from './Tooltip.tsx';
import { useShell } from './useShell.ts';
import { ENDINGS, useImport } from './useImport.ts';
import { useModels } from './useModels.ts';
import { useVoice } from './useVoice.ts';
import { VoiceSettings } from './VoiceSettings.tsx';
import { Waves } from './Waves.tsx';
import { Welcome } from './Welcome.tsx';

const TITLES: Record<Exclude<Panel, ''>, [string, string]> = {
  conversation: ['Conversation', 'With Kivon, on this computer'], history: ['Conversations', 'Saved on this computer'],
  library: ['Library', 'Your documents'], plugins: ['Plugins', 'What Kivon can be connected to'], activity: ['Activity', 'Reminders, approvals and tasks'],
  settings: ['Settings', ''], voice: ['Settings', ''], evidence: ['Source', 'What the answer was taken from'],
};

// The one preference this window keeps between starts. It is presentation only, so it stays in the web view's own storage.
const MOTION_KEY = 'docket.motion';
const savedMotion = (): Motion => {
  const value = localStorage.getItem(MOTION_KEY);
  return value === 'reduced' || value === 'full' ? value : 'auto';
};

export function ApplicationShell() {
  const [state, dispatch] = useReducer(reduce, initial);
  const [status, setStatus] = useState<Status | null>(null);
  const [history, setHistory] = useState<Conversations | null>(null);
  const [activity, setActivity] = useState<Activity | null>(null);
  const [activityError, setActivityError] = useState('');
  const [motion, setMotion] = useState<Motion>(savedMotion);
  useEffect(() => { localStorage.setItem(MOTION_KEY, motion); }, [motion]);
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
  const talk = useVoice({ sounds, say, onStartFailed: openVoiceSettings });
  const shell = useShell();
  const mail = useMail(ready, state.panel);
  const [plugin, setPlugin] = useState<'' | 'gmail'>('');
  // Gmail named in the message box: the question is asked of mail alone.
  const [withGmail, setWithGmail] = useState(false);
  useEffect(() => { if (mail.state !== 'connected') setWithGmail(false); }, [mail.state]);
  // Disconnecting erases the answers drawn from the account: read the conversation again, so they leave the screen too.
  const account = mail.gmail ? `${mail.state === 'connected'} ${mail.gmail.remembered}` : '';
  const accountShown = useRef('');
  useEffect(() => {
    if (!account || state.busy !== null || accountShown.current === account) return;
    const first = !accountShown.current;
    accountShown.current = account;
    if (!first) void reload();
  }, [account, state.busy]); // eslint-disable-line react-hooks/exhaustive-deps
  // Text size can also be changed from the keyboard, which the window program handles: read it again on opening.
  useEffect(() => { if (state.panel === 'settings' || state.panel === 'voice') shell.load(); }, [state.panel]);
  const { voice } = talk;

  const checkModels = useCallback(() => {
    setReadiness(null);
    setReadinessProblem('');
    bridge.readiness().then(setReadiness, e => setReadinessProblem(String(e)));
  }, []);
  useEffect(() => { if (ready) checkModels(); }, [ready, checkModels]);
  const models = useModels(ready);

  useEffect(() => {
    if (!state.interrupted) return;
    const timer = window.setTimeout(() => dispatch({ type: 'rested' }), 1600);
    return () => clearTimeout(timer);
  }, [state.interrupted]);

  const send = async (question: string, fromMail = false) => {
    const requestId = `ui-${crypto.randomUUID()}`;
    setProblem('');
    dispatch({ type: 'asked', requestId, question, mail: fromMail });
    try {
      await bridge.ask(question, state.conversation, requestId, state.selected.map(d => d.id), fromMail, event => dispatch({ type: 'event', requestId, event }));
    } catch (e) {
      dispatch({ type: 'failed', requestId, message: String(e) });
    }
    refreshActivity();
    refreshHistory().catch(() => {});
    // A question that failed for want of a model is explained at once, not at the next look.
    void models.refresh();
  };

  const talking = voice.running && (voice.state === 'processing' || voice.state === 'speaking' || voice.state === 'activated' || voice.phase === 'transcribing');
  const stop = useCallback(() => {
    if (talking) { void talk.tell('x'); dispatch({ type: 'stopped' }); }
    const requestId = state.busy;
    if (!requestId) return;
    dispatch({ type: 'cancelled', requestId });
    bridge.cancel(requestId).catch(e => setProblem(`Stopping failed: ${e}`));
  }, [state.busy, talking, talk.tell]);

  const toLibrary = { label: 'Show', run: () => dispatch({ type: 'panel', panel: 'library' }) };
  const importing = useImport(
    end => { if (panelNow.current !== 'library') show({ id: 'import', text: ENDINGS[end.state] ?? 'Adding documents finished.', ms: 10000, action: toLibrary }); },
    failed => { if (panelNow.current !== 'library') show({ id: 'import', text: failed, ms: 10000, action: toLibrary }); },
  );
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
  const showPlugins = (which: '' | 'gmail' = '') => { setPlugin(which); open('plugins'); };
  const askGmail = (text: string) => {
    setWithGmail(true);
    dispatch({ type: 'panel', panel: '' });
    window.setTimeout(() => { if (text) write(text, 'add'); else input.current?.focus(); }, 0);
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

  const chat = state.panel === '' || state.panel === 'conversation';
  const settings = state.panel === 'settings' || state.panel === 'voice';

  // Space held in the chat, outside any control, talks; letting go sends.
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const at = e.target instanceof Element ? e.target : document.body;
      const control = !!at.closest('input,textarea,select,button,summary,[role=switch]');
      if (e.ctrlKey || e.metaKey) {
        const k = e.key.toLowerCase();
        if (k === 'n') { e.preventDefault(); if (ready && state.busy === null) void startNew(); }
        else if (k === 'k') { e.preventDefault(); if (ready) open('history'); }
        else if (k === ',') { e.preventDefault(); setSection('general'); open('settings'); }
        return;
      }
      if (e.key === ' ' && chat && !control && !e.altKey) {
        e.preventDefault();
        if (!e.repeat && !talking) talk.hold();
        return;
      }
      // A letter typed anywhere in the conversation starts a request with it.
      if (chat && e.key.length === 1 && e.key !== ' ' && !e.altKey && !at.closest('input,textarea,select')) { e.preventDefault(); write(e.key, 'type'); }
      // Escape closes what is on top first; it stops the answer only when nothing is over the chat.
      if (e.key === 'Escape') { if (state.panel && state.panel !== 'conversation') dispatch({ type: 'panel', panel: '' }); else if (state.busy || talking) stop(); else if (state.panel) dispatch({ type: 'panel', panel: '' }); }
    };
    // A release is also assumed when the window loses the keyboard: its keyup would never arrive.
    const up = (e: KeyboardEvent) => { if (e.key === ' ') talk.release(); };
    const gone = () => talk.release();
    window.addEventListener('keydown', key);
    window.addEventListener('keyup', up);
    window.addEventListener('blur', gone);
    return () => { window.removeEventListener('blur', gone); window.removeEventListener('keydown', key); window.removeEventListener('keyup', up); };
  });

  const starting = talk.starting || talk.since > 0;
  const base = orbState(ready, state, talk.activity);
  const mode = connecting ? 'connecting' : base === 'idle' && starting && !voice.running ? 'starting' : base;
  const partial = voice.running ? voice.partial ?? '' : '';
  const [said, setSaid] = useState('');
  const heardText = voice.running && voice.heard?.outcome === 'taken' ? voice.heard.text : '';
  useEffect(() => { if (partial) setSaid(partial); }, [partial]);
  useEffect(() => { if (heardText) setSaid(heardText); }, [heardText]);
  useEffect(() => { if (mode === 'listening' && !partial) setSaid(''); }, [mode]);
  const words = ['listening', 'hearing', 'transcribing', 'thinking', 'speaking'].includes(mode) && state.turns.at(-1)?.question !== said ? said : '';

  // One question is on the desk at a time: the newest, unless an earlier one was chosen.
  const flow = useRef<HTMLDivElement>(null);
  const [picked, setPicked] = useState('');
  const lastTurn = state.turns.at(-1);
  const shown = state.turns.find(t => t.requestId === picked) ?? lastTurn ?? null;
  // A new question, or another conversation, is brought to the desk and read from its top.
  useEffect(() => { setPicked(''); }, [state.turns.length, state.conversation]);
  useEffect(() => { flow.current?.scrollTo({ top: 0 }); }, [shown?.requestId, shown?.done]);

  const scope = state.selected.map(d => d.id).join('\n');
  useEffect(() => { bridge.voiceScope(scope ? scope.split('\n') : []).catch(e => setProblem(String(e))); }, [scope, voice.running]);
  // The service keeps them with the conversation, for questions that are spoken.
  useEffect(() => {
    if (ready && state.conversation) bridge.conversationScope(state.conversation, scope ? scope.split('\n') : []).catch(e => setProblem(String(e)));
  }, [ready, state.conversation, scope]);
  const noLookup = lookupUnavailable(status?.about);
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

  // What the documents suggest asking about, and whether there are any.
  const [documents, setDocuments] = useState<string[]>([]);
  const [empty, setEmpty] = useState(false);
  useEffect(() => {
    if (ready && chat) bridge.documents().then(d => { setDocuments(d.documents.slice(0, 1).map(x => x.name)); setEmpty(d.total === 0); }, () => setEmpty(false));
  }, [ready, chat, importing.running]);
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
  const [title, meta] = state.panel ? TITLES[state.panel] : ['', ''];
  const showSection = (s: SettingsSection) => { if (s === 'voice') open('voice'); else { setSection(s); open('settings'); } };
  const mine = activity?.actions.actions.filter(a => a.conversation === state.conversation) ?? [];
  const asked = activity?.memory.proposals.filter(p => p.conversation === state.conversation) ?? [];
  const waiting = (activity?.memory.proposals.length ?? 0) + (activity?.actions.actions.filter(a => a.state === 'awaiting_approval').length ?? 0) + (activity?.memory.notices.length ?? 0);
  const elsewhere = waiting - asked.length - mine.filter(a => a.state === 'awaiting_approval').length - (activity?.memory.notices.length ?? 0);
  const chatting = state.turns.length > 0 || mine.length > 0 || asked.length > 0;

  return (
    <div id="app" className={[mode, reduced && 'reduced', suspended && 'suspended'].filter(Boolean).join(' ')}>
      <header inert={settings}>
        <button className="brand" onClick={() => open('')} aria-label="Kivon: back to the chat">KIVON</button>
        <div className="tools">
          {(live || mutedNow) && (
            <button className={`chip mic${live ? ' live' : ''}`} onClick={talk.mute} data-tip={live ? 'The microphone is on. Press to mute.' : 'Press to unmute'}>
              {live ? <MicIcon /> : <MuteIcon />}<span>{mutedNow ? 'Muted' : voice.running && voice.mode === 'wake' ? 'Wake phrase' : voice.running && voice.mode === 'continuous' ? `${voice.continuous_remaining_s ?? ''}s` : 'Mic on'}</span>
            </button>
          )}
          {importing.running && (
            <button className="chip adding" onClick={() => open('library')} data-tip="Adding documents">
              <span className="working">Adding {importing.progress ? `${importing.progress.done}/${importing.progress.total}` : '…'}</span>
            </button>
          )}
          <button className={`chip net${lookup && !noLookup ? ' online' : ''}`} onClick={() => showSection('privacy')} data-tip={lookup && !noLookup ? 'Live questions are sent to search engines. Documents and mail are not.' : 'Internet lookup is off. Nothing you ask leaves this computer.'}>
            <InternetIcon /><span>{!ready ? 'Connecting' : lookup && !noLookup ? 'Internet on' : 'On-device'}</span>
          </button>
        </div>
        <nav className="tabs" aria-label="Primary">
          <button onClick={() => open('')} aria-current={chat ? 'page' : undefined}>Chat</button>
          <button onClick={startNew} disabled={!ready || state.busy !== null} data-tip={state.busy !== null ? 'Stop the current answer first' : 'New conversation (Ctrl+N)'} aria-label="New conversation">New</button>
          <button onClick={() => open('history')} aria-current={state.panel === 'history' ? 'page' : undefined} disabled={!ready} data-tip="Earlier conversations (Ctrl+K)">History</button>
          <button onClick={() => open('library')} aria-current={state.panel === 'library' ? 'page' : undefined}>Library</button>
          <button onClick={() => showPlugins()} aria-current={state.panel === 'plugins' ? 'page' : undefined}>Plugins</button>
          <button onClick={() => open('activity')} aria-label={waiting ? `Activity, ${waiting} waiting` : 'Activity'} aria-current={state.panel === 'activity' ? 'page' : undefined}>Activity{waiting > 0 && <b className="badge">{waiting}</b>}</button>
          <button onClick={() => { setSection('general'); toggle('settings'); }} data-tip="Settings (Ctrl+,)" aria-expanded={settings}>Settings</button>
        </nav>
      </header>
      <main className="workspace" inert={settings}>
        <section className={`center ${chatting ? 'chatting' : 'fresh'}`} inert={!chat}>
          <div className="flow" ref={flow}>
            {!chatting && (
              <div className="hero">
                <KivonPresence mode={mode} partial={words} suggestions={suggestions} since={mode === 'starting' ? talk.since : 0} noModel={models.trouble !== null} onCancelStart={talk.cancelStart} onVoiceSettings={() => open('voice')} onLibrary={() => open('library')}
                  library={{ empty: ready && empty, reading: importing.running ? { done: importing.progress?.done ?? 0, total: importing.progress?.total ?? 0 } : null, choosing: importing.choosing, add: folder => void importing.add(folder) }} />
              </div>
            )}
            {ready && !welcomed && !chatting && <ModelHelp models={models} busy={state.busy !== null || importing.running} />}
            {ready && !welcomed && !chatting && <Welcome models={models} documents={documents.length > 0} onDocuments={() => open('library')} onVoice={() => open('voice')} onDone={() => setWelcomed(true)} />}
            {!ready && status && !connecting && <RecoveryState problem={status.problem ?? ''} />}
            {chatting && <Desk turn={shown} latest={shown === null || shown === lastTurn} actions={mine} proposals={asked} confirmation={confirmation} busy={state.busy !== null} onRetry={send} onEdit={(q, fromMail) => { setWithGmail(!!fromMail && mail.state === 'connected'); write(q, 'add'); }} onReply={() => input.current?.focus()} onStop={stop} onLibrary={() => open('library')} onLookup={lookup === false && !noLookup ? lookUp : undefined} onEvidence={(taskId, chunkId, chunks) => dispatch({ type: 'evidence', taskId, chunkId, chunks })} />}
          </div>
          <div className="deck">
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
            {elsewhere > 0 && <div className="notice-line" role="status"><span>{elsewhere === 1 ? 'Something is waiting for your approval.' : `${elsewhere} things are waiting for your approval.`}</span><button onClick={() => open('activity')}>Review</button></div>}
            {chatting && shown !== lastTurn && (mine.some(a => a.state === 'awaiting_approval') || asked.length > 0) && <div className="notice-line" role="status"><span>Something in this conversation is waiting for your approval.</span><button onClick={() => setPicked('')}>Show</button></div>}
            {importing.running && chatting && <div className="notice-line" role="status"><span>Still reading your files{importing.progress ? `: ${importing.progress.done} of ${importing.progress.total}` : ''}. Answers may miss what is not read yet.</span><button onClick={() => open('library')}>Show</button></div>}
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
            {chatting && mode === 'error' && <div className="notice-line bad" role="alert"><span><b>Microphone problem.</b> Nothing you say is being taken. Typing still works.</span><button onClick={() => open('voice')}>Voice settings</button></div>}
            {welcomed || chatting ? <ModelHelp models={models} busy={state.busy !== null || importing.running} /> : null}
            {state.selected.length > 0 && (
              <div className="scope">
                <details>
                  <summary>{state.selected.length === 1 ? `Only: ${state.selected[0].name}` : `Only ${state.selected.length} documents`}</summary>
                  <ul>{state.selected.map(d => <li key={d.id}><span>{d.name}</span><button onClick={() => dispatch({ type: 'choose', document: d })} aria-label={`Stop limiting to ${d.name}`}><CloseIcon /></button></li>)}</ul>
                </details>
                <button onClick={() => dispatch({ type: 'unchoose' })}>Search all documents</button>
              </div>
            )}
            <PastQuestions turns={state.turns} current={shown?.requestId ?? ''} onPick={setPicked} />
            {chatting && !['idle', 'thinking', 'error'].includes(mode) && (
              <p className="voice-state" role="status"><b>{WORDS[mode][0]}</b>{words && <span className="live">{words}</span>}</p>
            )}
            <div className="write">
              <ConversationComposer ref={input} draft={draft} ready={ready} busy={state.busy !== null} onSend={q => void send(q, !!withGmail)} onStop={stop} onLibrary={() => open('library')}
                onSent={() => setWithGmail(false)}
                tag={withGmail && <span className="tagged"><GmailLogo size={16} />Gmail<button type="button" onClick={() => { setWithGmail(false); input.current?.focus(); }} aria-label="Remove Gmail"><CloseIcon /></button></span>}
                plugins={<Menu up label="Plugins" className="plugins-button" button={<><PluginIcon /><span>Plugins</span></>}>
                  {mail.state === 'connected'
                    ? <button type="button" onClick={() => askGmail('')}><GmailLogo size={18} />Gmail</button>
                    : <button type="button" onClick={() => showPlugins('gmail')}><GmailLogo size={18} />Set up Gmail</button>}
                  <button type="button" onClick={() => showPlugins()}>All plugins</button>
                </Menu>}
                listening={mode === 'listening' || mode === 'hearing'} micSends={talk.pressed || (voice.running && voice.ptt === true)}
                waves={reduced ? null : mode === 'listening' || mode === 'hearing' ? <Waves source="in" /> : mode === 'speaking' && voice.running && voice.output_db !== undefined ? <Waves source="out" /> : null}
                voice={<VoiceButtons stoppable={talking && state.busy === null} voice={voice} pressed={talk.pressed} before={talk.before} onStop={stop} onMic={talk.onMic} onMute={talk.mute} />} />
            </div>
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
            {state.panel === 'history' && <HistoryList history={history} hidden={going} busy={state.busy !== null} onSelect={select} onDelete={forget} />}
            {state.panel === 'library' && <LibraryPanel ready={ready} busy={state.busy !== null} selected={state.selected} onChoose={d => dispatch({ type: 'choose', document: d })} onList={inLibrary} onRemoved={reload} importing={importing} />}
            {state.panel === 'plugins' && <PluginsPanel mail={mail} open={plugin} onOpen={setPlugin} onAsk={askGmail} />}
            {state.panel === 'activity' && <ActivityDrawer activity={activity} error={activityError} confirmation={confirmation} refresh={refreshActivity} onAsk={text => { dispatch({ type: 'panel', panel: '' }); window.setTimeout(() => write(text, 'add'), 0); }} />}
              </div>
            </div>
          </section>
        )}
      </main>
      {settings && (
        <SettingsDialog section={state.panel === 'voice' ? 'voice' : section} onSection={showSection} onClose={() => dispatch({ type: 'panel', panel: '' })}
          status={status} motion={motion} onMotion={setMotion} systemReduced={systemReduced} shell={shell} sounds={sounds} onSounds={setSounds}
          onWelcome={() => { setWelcomed(false); dispatch({ type: 'panel', panel: '' }); }}
          voice={<VoiceSettings voice={voice} readiness={readiness} send={c => void talk.tell(c)} problem={talk.problem} shell={shell} onMute={talk.mute} onStart={talk.start} />}
          modelState={models} busy={state.busy !== null || importing.running}
          models={<ModelReadiness readiness={readiness} problem={readinessProblem} onCheck={checkModels} />} />
      )}
      {importing.dragging && <div className="dropzone" aria-hidden="true"><p>Drop to add to your library</p></div>}
      <Toasts toasts={toasts} drop={drop} />
      <Tooltip />
    </div>
  );
}
