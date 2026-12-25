import type { Readiness } from '../ipc/contract.ts';
import { Row } from './SettingsPanel.tsx';

const WORDS = { ready: 'Ready', needs_install: 'Not installed', unknown: 'Cannot check' };

export function ModelReadiness({ readiness, problem, onCheck }: { readiness: Readiness | null; problem: string; onCheck: () => void }) {
  return (
    <div className="section">
      <div className="section-title">Models and engines</div>
      {!readiness && !problem && <p>Checking…</p>}
      {problem && <p role="alert">{problem}</p>}
      {readiness && <div className="group">{readiness.features.map(f => (
        <Row key={f.id} title={f.title} help={f.status !== 'ready' && f.action ? `In a terminal: ${f.action}` : undefined}><span className="tag">{WORDS[f.status] ?? f.status}</span></Row>
      ))}</div>}
      <div className="buttons"><button className="secondary" onClick={onCheck}>Check again</button></div>
    </div>
  );
}
