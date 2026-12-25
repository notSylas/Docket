import type { Readiness } from '../ipc/contract.ts';
import { Row } from './SettingsPanel.tsx';

const WORDS = { ready: 'Ready', needs_install: 'Not installed', unknown: 'Cannot check' };

export function ModelReadiness({ readiness, problem, onCheck }: { readiness: Readiness | null; problem: string; onCheck: () => void }) {
  return (
    <>
      <h3>Models and engines</h3>
      {!readiness && !problem && <p className="note">Checking…</p>}
      {problem && <p className="note" role="alert">{problem}</p>}
      {readiness?.features.map(f => (
        <Row key={f.id} title={f.title} help={f.status !== 'ready' && f.action ? `In a terminal: ${f.action}` : undefined}><span className="value">{WORDS[f.status] ?? f.status}</span></Row>
      ))}
      <div className="buttons"><button className="secondary" onClick={onCheck}>Check again</button></div>
    </>
  );
}
