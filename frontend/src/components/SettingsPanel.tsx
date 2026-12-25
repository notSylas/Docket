import { useEffect, useState, type ReactNode } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Status } from '../ipc/contract.ts';
import { ModelEndpoint } from './ModelEndpoint.tsx';

export type Motion = 'auto' | 'reduced' | 'low' | 'full';

export function SettingsPanel({ status, motion, onMotion, lowered, children }: { status: Status | null; motion: Motion; onMotion: (m: Motion) => void; lowered: boolean; children?: ReactNode }) {
  const about = (status?.about ?? {}) as Record<string, unknown>;
  const capabilities = Array.isArray(about.capabilities) ? (about.capabilities as { name?: string; state?: string; note?: string }[]) : [];
  const never = Array.isArray(about.never) ? (about.never as string[]) : [];
  return (
    <>
      <div className="section">
        <div className="section-title">Appearance</div>
        <label className="field">Animation
          <select value={motion} onChange={e => onMotion(e.target.value as Motion)}>
            <option value="auto">Automatic{lowered ? ' (lowered: frames were slow)' : ''}</option>
            <option value="full">Full</option>
            <option value="low">Light</option>
            <option value="reduced">Reduced motion</option>
          </select>
        </label>
      </div>
      <div className="section">
        <div className="section-title">Runtime</div>
        <div className="item"><strong>{status?.ready ? 'Connected to the assistant' : 'Not connected'}</strong>
          <p>Model: {String(about.model ?? 'unknown')}</p><p>Data folder: {String(about.data_dir ?? 'unknown')}</p>
          <p>Encrypted: {about.encrypted ? 'yes' : 'no'} · Approvals from this window: {status?.approvals ? 'yes' : 'no'}</p>
          {status?.problem && <p role="alert">{status.problem}</p>}
        </div>
      </div>
      <ModelEndpoint />
      <Internet />
      {children}
      <div className="section">
        <div className="section-title">Capabilities</div>
        {capabilities.map((c, i) => <div className="item" key={i}><div className="row"><strong>{c.name}</strong><span className="tag">{c.state}</span></div><p>{c.note}</p></div>)}
      </div>
      <div className="section">
        <div className="section-title">Not connected to this window yet</div>
        <p className="small">Correcting saved memory by button, the mail inbox, and the application and record viewers. The earlier window still has them: start without --ui web.</p>
      </div>
      {never.length > 0 && <p className="small">Docket never does this: {never.join('; ')}.</p>}
    </>
  );
}

function Internet() {
  const [on, setOn] = useState(false);
  const [problem, setProblem] = useState('');
  const save = (set: boolean | null) => bridge.lookup(set).then(v => { setOn(v); setProblem(''); }, e => setProblem(String(e)));
  useEffect(() => { save(null); }, []);
  return (
    <div className="section">
      <div className="section-title">Internet</div>
      <div className="item">
        <label className="choose"><input type="checkbox" checked={on} onChange={e => save(e.target.checked)} /><span>Look things up on the internet</span></label>
        <p>For live questions such as weather, news and prices. The words of your question are sent to search engines; your documents and mail are not.</p>
        {problem && <p role="alert">{problem}</p>}
      </div>
    </div>
  );
}
