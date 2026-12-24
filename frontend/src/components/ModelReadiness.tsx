import type { Readiness } from '../ipc/contract.ts';

const WORDS = { ready: 'Ready', needs_install: 'Not installed', unknown: 'Cannot check' };

export function ModelReadiness({ readiness, problem, onCheck }: { readiness: Readiness | null; problem: string; onCheck: () => void }) {
  return (
    <div className="section">
      <div className="section-title">Models and engines</div>
      {!readiness && !problem && <p>Checking…</p>}
      {problem && <p role="alert">{problem}</p>}
      {readiness?.features.map(f => (
        <div className="item" key={f.id}>
          <div className="row"><strong>{f.title}</strong><span className="tag">{WORDS[f.status] ?? f.status}</span></div>
          {f.status !== 'ready' && f.action && <p>In a terminal: {f.action}</p>}
        </div>
      ))}
      <div className="buttons"><button className="secondary" onClick={onCheck}>Check again</button></div>
    </div>
  );
}
