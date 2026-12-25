import type { Readiness } from '../ipc/contract.ts';
import { Row } from './SettingsPanel.tsx';

const WORDS = { ready: 'Ready', needs_install: 'Not installed', unknown: 'Could not check' };

export function ModelReadiness({ readiness, problem, onCheck }: { readiness: Readiness | null; problem: string; onCheck: () => void }) {
  return (
    <>
      <h3>What is installed</h3>
      {!readiness && !problem && <p className="note">Checking…</p>}
      {problem && <><p className="note" role="alert">Kivon could not check what is installed.</p><details className="note"><summary>Details</summary>{problem}</details></>}
      {readiness?.features.map(f => (
        <Row key={f.id} title={f.title} help={f.status !== 'ready' && f.action ? <details><summary>How to install</summary>For whoever set up this computer, in a terminal: <code>{f.action}</code></details> : undefined}><span className="value">{WORDS[f.status] ?? f.status}</span></Row>
      ))}
      <div className="buttons"><button className="secondary" onClick={onCheck}>Check again</button></div>
    </>
  );
}
