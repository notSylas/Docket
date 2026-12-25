import { useEffect, useState, type ReactNode } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Status } from '../ipc/contract.ts';
import { ModelEndpoint } from './ModelEndpoint.tsx';

export type Motion = 'auto' | 'reduced' | 'low' | 'full';

/** One setting: what it is on the left, its control on the right. */
export function Row({ title, help, children }: { title: string; help?: ReactNode; children?: ReactNode }) {
  return (
    <div className="setting">
      <div className="what"><strong>{title}</strong>{help && <small>{help}</small>}</div>
      {children}
    </div>
  );
}

export function SettingsPanel({ status, motion, onMotion, lowered, voice, onVoice, models }: { status: Status | null; motion: Motion; onMotion: (m: Motion) => void; lowered: boolean; voice: string; onVoice: () => void; models: ReactNode }) {
  const [advanced, setAdvanced] = useState(false);
  const about = (status?.about ?? {}) as Record<string, unknown>;
  const capabilities = Array.isArray(about.capabilities) ? (about.capabilities as { name?: string; state?: string; note?: string }[]) : [];
  const never = Array.isArray(about.never) ? (about.never as string[]) : [];
  return (
    <>
      <p className={`health${status?.ready ? '' : ' down'}`} role="status">{status?.ready ? 'Connected to the assistant' : 'Not connected'}</p>
      {status?.problem && <p role="alert">{status.problem}</p>}
      <div className="group">
        <Row title="Microphone and speaker" help={voice}><button className="secondary" onClick={onVoice}>Set up and test</button></Row>
        <Internet />
        <Row title="Animation" help={lowered && motion === 'auto' ? 'Lowered, because frames were slow.' : undefined}>
          <select aria-label="Animation" value={motion} onChange={e => onMotion(e.target.value as Motion)}>
            <option value="auto">Automatic</option>
            <option value="full">Full</option>
            <option value="low">Light</option>
            <option value="reduced">Reduced motion</option>
          </select>
        </Row>
      </div>
      <button className="disclose" aria-expanded={advanced} onClick={() => setAdvanced(a => !a)}>Advanced</button>
      {advanced && (
        <>
          <ModelEndpoint />
          {models}
          <div className="section">
            <div className="section-title">This installation</div>
            <div className="group">
              <Row title="Model">{<span className="value">{String(about.model ?? 'unknown')}</span>}</Row>
              <Row title="Data folder" help={String(about.data_dir ?? 'unknown')} />
              <Row title="Encrypted"><span className="value">{about.encrypted ? 'Yes' : 'No'}</span></Row>
              <Row title="Approvals from this window"><span className="value">{status?.approvals ? 'Yes' : 'No'}</span></Row>
            </div>
          </div>
          <div className="section">
            <div className="section-title">Capabilities</div>
            <div className="group">{capabilities.map((c, i) => <Row key={i} title={String(c.name)} help={c.note}><span className="tag">{c.state}</span></Row>)}</div>
          </div>
          <p className="small">Correcting saved memory by button, the mail inbox, and the application and record viewers are not in this window yet. The earlier window still has them: start without --ui web.</p>
          {never.length > 0 && <p className="small">Docket never does this: {never.join('; ')}.</p>}
        </>
      )}
    </>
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
