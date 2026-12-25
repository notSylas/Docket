import { useEffect, useRef, useState, type ReactNode } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { LibraryInfo, Status } from '../ipc/contract.ts';
import { CopyButton } from './ConversationWorkspace.tsx';
import { CloseIcon, InfoIcon, InternetIcon, MicIcon, ModelIcon, SettingsIcon } from './icons.tsx';
import { ModelChoice } from './ModelChoice.tsx';
import { ModelEndpoint } from './ModelEndpoint.tsx';
import { ModelHelp } from './ModelHelp.tsx';
import type { ModelState } from './useModels.ts';
import type { Shell } from './useShell.ts';
import { lookupUnavailable } from '../state/store.ts';

export type Motion = 'auto' | 'reduced' | 'low' | 'full';

const SECTIONS = [
  ['general', 'General', SettingsIcon], ['voice', 'Voice & audio', MicIcon], ['privacy', 'Privacy & data', InternetIcon],
  ['model', 'Model', ModelIcon], ['about', 'About', InfoIcon],
] as const;
export type SettingsSection = (typeof SECTIONS)[number][0];

const SHORTCUTS = [
  ['Talk (hold, then let go)', 'Space'], ['New conversation', 'Ctrl + N'], ['Search conversations', 'Ctrl + K'], ['Settings', 'Ctrl + ,'],
  ['Larger or smaller text', 'Ctrl + plus or minus'], ['New line in a message', 'Shift + Enter'], ['Close, or stop', 'Esc'],
];
const SIZES = [0.7, 0.8, 0.9, 1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 1.9, 2];
/** The service still calls the product by its old name in a few sentences. */
const named = (text: string) => text.replace(/\bDocket\b/g, 'Kivon');

export function Switch({ label, checked, onChange }: { label: string; checked: boolean; onChange: (on: boolean) => void }) {
  return <input type="checkbox" role="switch" className="switch" aria-label={label} checked={checked} onChange={e => onChange(e.target.checked)} />;
}

/** One setting: what it is on the left, its control on the right. */
export function Row({ title, help, children }: { title: string; help?: ReactNode; children?: ReactNode }) {
  return (
    <div className="setting">
      <div className="what"><strong>{title}</strong>{help && <small>{help}</small>}</div>
      {children}
    </div>
  );
}

interface Props {
  section: SettingsSection; onSection: (s: SettingsSection) => void; onClose: () => void; status: Status | null;
  motion: Motion; onMotion: (m: Motion) => void; lowered: boolean; systemReduced: boolean;
  shell: Shell; sounds: boolean; onSounds: (on: boolean) => void;
  onWelcome: () => void; voice: ReactNode; models: ReactNode; modelState: ModelState; busy: boolean;
}

export function SettingsDialog({ section, onSection, onClose, status, motion, onMotion, lowered, systemReduced, shell, sounds, onSounds, onWelcome, voice, models, modelState, busy }: Props) {
  const about = (status?.about ?? {}) as Record<string, unknown>;
  const capabilities = Array.isArray(about.capabilities) ? (about.capabilities as { name?: string; state?: string; note?: string }[]) : [];
  const never = Array.isArray(about.never) ? (about.never as string[]) : [];
  // What runs only on made-up test data is not offered as something it can do for the person.
  const offered = capabilities.filter(c => c.state === 'on');
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.focus(); }, []);
  const title = SECTIONS.find(s => s[0] === section)![1];
  const [library, setLibrary] = useState<LibraryInfo | null>(null);
  const [openProblem, setOpenProblem] = useState('');
  useEffect(() => { bridge.libraryInfo().then(setLibrary, () => setLibrary(null)); }, []);
  const folder = library?.folder || String(about.data_dir ?? '');
  const kept = shell.settings;
  const zoom = Math.round((kept?.zoom ?? 1) * 10) / 10;
  return (
    <div className="veil" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="settings" role="dialog" aria-modal="true" aria-label="Settings" tabIndex={-1} ref={box}>
        <div className="settings-head"><h2>Settings</h2><button onClick={onClose} aria-label="Close settings" data-tip="Close (Esc)"><CloseIcon /></button></div>
        <nav aria-label="Settings sections">
          {SECTIONS.map(([id, label, Glyph]) => <button key={id} aria-current={id === section ? 'page' : undefined} onClick={() => onSection(id)}><Glyph />{label}</button>)}
        </nav>
        <div className="settings-body drawer-content" key={section} tabIndex={0}>
          {section !== 'voice' && <h3>{title}</h3>}
          {section === 'general' && <>
            {!status?.ready && <p className="note" role="alert">Kivon is not running, so some settings cannot be read.</p>}
            {shell.problem && <p className="note" role="alert">{shell.problem}</p>}
            {kept && <Row title="Text size" help="Also Ctrl and plus or minus.">
              <select aria-label="Text size" value={zoom} onChange={e => shell.save({ zoom: Number(e.target.value) })}>
                {SIZES.map(value => <option key={value} value={value}>{Math.round(value * 100)}%</option>)}
              </select>
            </Row>}
            <Row title="Sounds" help="A short note when the microphone opens or closes, and when something fails.">
              <Switch label="Sounds" checked={sounds} onChange={onSounds} />
            </Row>
            {kept && <Row title="Reminder sound" help="Plays with the desktop notification when something is due.">
              <Switch label="Reminder sound" checked={kept.notify_sound} onChange={on => shell.save({ notify_sound: on })} />
            </Row>}
            <Row title="Animation" help={systemReduced ? 'Your computer asks for less motion, so motion stays reduced.' : lowered && motion === 'auto' ? 'Lowered, because the screen was drawing slowly.' : 'Automatic follows your computer.'}>
              <select aria-label="Animation" value={motion} onChange={e => onMotion(e.target.value as Motion)}>
                <option value="auto">Automatic</option>
                <option value="full" disabled={systemReduced}>Full</option>
                <option value="low">Light</option>
                <option value="reduced">Reduced motion</option>
              </select>
            </Row>
            <Row title="Introduction" help="The short first-run guide.">
              <button className="secondary" onClick={onWelcome}>Show again</button>
            </Row>
            <h3>Keyboard shortcuts</h3>
            {SHORTCUTS.map(([what, keys]) => <Row key={what} title={what}><kbd>{keys}</kbd></Row>)}
          </>}
          {section === 'voice' && voice}
          {section === 'privacy' && <>
            <Internet unavailable={lookupUnavailable(status?.about)} />
            <Row title="Encryption" help={about.encrypted ? 'Your saved data is encrypted.' : 'Conversations, memory and reminders are saved as ordinary files that other programs under your account can read.'}>
              <span className="value">{about.encrypted ? 'On' : 'Off'}</span>
            </Row>
            {folder && <Row title="Where your data is kept" help={folder}>
              <div className="pair">
                <CopyButton text={folder} label="Copy folder path" />
                {library?.exists && <button className="secondary" onClick={() => bridge.libraryOpen().then(() => setOpenProblem(''), e => setOpenProblem(String(e)))}>Open folder</button>}
              </div>
            </Row>}
            {openProblem && <p className="note" role="alert">{openProblem}</p>}
            {status?.ready && !status.approvals && <p className="note" role="alert">Actions cannot be approved in this window. Close Kivon and open it from the applications menu.</p>}
            {never.length > 0 && <p className="note">Kivon never does this: {never.map(named).join('; ')}.</p>}
            <p className="note">Kivon is experimental. Use test documents, not anything you cannot afford to lose or expose.</p>
          </>}
          {section === 'model' && <>
            <ModelHelp models={modelState} busy={busy} />
            <ModelChoice models={modelState} busy={busy} fallback={typeof about.model === 'string' ? about.model : null} />
            {models}
            <details className="advanced"><summary>Advanced</summary><ModelEndpoint restart={modelState.state?.restart === true} busy={busy} /></details>
          </>}
          {section === 'about' && <>
            <Row title="Kivon" help="A private assistant for your documents, reminders and questions. It runs on your computer."><span className="value">Experimental · 0.1.0</span></Row>
            {offered.length > 0 && <h3>What it can do</h3>}
            {offered.map((c, i) => <Row key={i} title={named(String(c.name))} help={c.note ? named(c.note) : undefined} />)}
            <h3>Credits</h3>
            <p className="note">The Geist typeface is used under the SIL Open Font License.</p>
          </>}
        </div>
      </div>
    </div>
  );
}

function Internet({ unavailable }: { unavailable: boolean }) {
  const [on, setOn] = useState<boolean | null>(null);
  const [problem, setProblem] = useState('');
  const save = (set: boolean | null) => bridge.lookup(set).then(v => { setOn(v); setProblem(''); }, e => setProblem(String(e)));
  useEffect(() => { save(null); }, []);
  return (
    <>
      <Row title="Look things up on the internet" help={unavailable ? 'Not available: the part that looks things up is not installed, so nothing is sent.' : 'For weather, news and prices. The words of your question go to search engines and weather services; your documents and mail do not.'}>
        {unavailable
          ? <input type="checkbox" role="switch" className="switch" aria-label="Look things up on the internet" checked={false} disabled readOnly />
          : on === null
          ? <span className="value">{problem ? 'Unknown' : 'Checking…'}</span>
          : <input type="checkbox" role="switch" className="switch" aria-label="Look things up on the internet" checked={on} onChange={e => save(e.target.checked)} />}
      </Row>
      {problem && <p className="note" role="alert">{problem}</p>}
    </>
  );
}
