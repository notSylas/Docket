import { useEffect, useRef, useState, type ReactNode } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Status } from '../ipc/contract.ts';
import { CloseIcon, InfoIcon, InternetIcon, MicIcon, ModelIcon, SettingsIcon } from './icons.tsx';
import { ModelEndpoint } from './ModelEndpoint.tsx';

export type Motion = 'auto' | 'reduced' | 'low' | 'full';

const SECTIONS = [
  ['general', 'General', SettingsIcon], ['voice', 'Voice & audio', MicIcon], ['privacy', 'Privacy & data', InternetIcon],
  ['model', 'Model', ModelIcon], ['about', 'About', InfoIcon],
] as const;
export type SettingsSection = (typeof SECTIONS)[number][0];

/** One setting: what it is on the left, its control on the right. */
export function Row({ title, help, children }: { title: string; help?: ReactNode; children?: ReactNode }) {
  return (
    <div className="setting">
      <div className="what"><strong>{title}</strong>{help && <small>{help}</small>}</div>
      {children}
    </div>
  );
}

export function SettingsDialog({ section, onSection, onClose, status, motion, onMotion, lowered, sounds, onSounds, voice, models }: { section: SettingsSection; onSection: (s: SettingsSection) => void; onClose: () => void; status: Status | null; motion: Motion; onMotion: (m: Motion) => void; lowered: boolean; sounds: boolean; onSounds: (on: boolean) => void; voice: ReactNode; models: ReactNode }) {
  const about = (status?.about ?? {}) as Record<string, unknown>;
  const capabilities = Array.isArray(about.capabilities) ? (about.capabilities as { name?: string; state?: string; note?: string }[]) : [];
  const never = Array.isArray(about.never) ? (about.never as string[]) : [];
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { box.current?.focus(); }, []);
  const title = SECTIONS.find(s => s[0] === section)![1];
  return (
    <div className="veil" onClick={e => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="settings" role="dialog" aria-modal="true" aria-label="Settings" tabIndex={-1} ref={box}>
        <div className="settings-head"><h2>Settings</h2><button onClick={onClose} aria-label="Close panel" data-tip="Close (Esc)"><CloseIcon /></button></div>
        <nav aria-label="Settings sections">
          {SECTIONS.map(([id, label, Glyph]) => <button key={id} aria-current={id === section ? 'page' : undefined} onClick={() => onSection(id)}><Glyph />{label}</button>)}
        </nav>
        <div className="settings-body drawer-content" key={section} tabIndex={0}>
          {section !== 'voice' && <h3>{title}</h3>}
          {section === 'general' && <>
            <Row title="Assistant" help={status?.problem}><span className="value">{status?.ready ? 'Connected to the assistant' : 'Not connected'}</span></Row>
            <Row title="Sounds" help="A short note when the microphone opens and closes.">
              <input type="checkbox" role="switch" className="switch" aria-label="Sounds" checked={sounds} onChange={e => onSounds(e.target.checked)} />
            </Row>
            <Row title="Animation" help={lowered && motion === 'auto' ? 'Lowered, because frames were slow.' : 'Automatic follows your system.'}>
              <select aria-label="Animation" value={motion} onChange={e => onMotion(e.target.value as Motion)}>
                <option value="auto">Automatic</option>
                <option value="full">Full</option>
                <option value="low">Light</option>
                <option value="reduced">Reduced motion</option>
              </select>
            </Row>
          </>}
          {section === 'voice' && voice}
          {section === 'privacy' && <Internet />}
          {section === 'model' && <><ModelEndpoint />{models}</>}
          {section === 'about' && <>
            <Row title="Data folder" help={String(about.data_dir ?? 'unknown')} />
            <Row title="Encrypted"><span className="value">{about.encrypted ? 'Yes' : 'No'}</span></Row>
            <Row title="Approvals from this window"><span className="value">{status?.approvals ? 'Yes' : 'No'}</span></Row>
            {capabilities.length > 0 && <h3>What it can do</h3>}
            {capabilities.map((c, i) => <Row key={i} title={String(c.name)} help={c.note}><span className="value">{c.state}</span></Row>)}
            <h3>Not in this window yet</h3>
            <p className="note">Correcting saved memory by button, the mail inbox, and the application and record viewers. The earlier window still has them: start without --ui web.</p>
            {never.length > 0 && <p className="note">Docket never does this: {never.join('; ')}.</p>}
          </>}
        </div>
      </div>
    </div>
  );
}

function Internet() {
  const [on, setOn] = useState(false);
  const [problem, setProblem] = useState('');
  const save = (set: boolean | null) => bridge.lookup(set).then(v => { setOn(v); setProblem(''); }, e => setProblem(String(e)));
  useEffect(() => { save(null); }, []);
  return (
    <Row title="Look things up on the internet" help={problem || 'For weather, news and prices. Your question goes to search engines; your documents and mail do not.'}>
      <input type="checkbox" role="switch" className="switch" aria-label="Look things up on the internet" checked={on} onChange={e => save(e.target.checked)} />
    </Row>
  );
}
