import type { ActionView } from '../ipc/contract.ts';
import { timeLeft } from '../state/when.ts';
import { RetryIcon } from './icons.tsx';
import type { Confirmation } from './SecureConfirmationBridge.ts';

const STATES: Record<string, string> = {
  awaiting_approval: 'Waiting for your approval', approved: 'Approved', executing: 'Carrying out', verifying: 'Checking', succeeded: 'Done and checked',
  failed: 'Failed', rejected: 'Rejected', expired: 'Expired', invalidated: 'No longer valid', cancelled: 'Cancelled', denied: 'Not permitted',
  unknown_outcome: 'Outcome unknown', reconciled: 'Checked',
};
// How an action ended when it did not simply work. The service's own account of it follows.
const ENDED_BADLY: Record<string, { tone: 'bad' | 'caution'; title: string; advice: string }> = {
  failed: { tone: 'bad', title: 'Action failed', advice: '' },
  unknown_outcome: { tone: 'bad', title: 'Outcome unknown', advice: 'Check where it would have gone before asking again, so that it is not done twice.' },
  denied: { tone: 'bad', title: 'Not permitted', advice: 'It was not done.' },
  expired: { tone: 'caution', title: 'Approval expired', advice: 'It was not done. Ask again if you still want it.' },
  invalidated: { tone: 'caution', title: 'No longer valid: something changed', advice: 'Ask again to see it as it is now.' },
};

export function ActionPreview({ action, confirmation, onAskAgain }: { action: ActionView; confirmation: Confirmation; onAskAgain?: () => void }) {
  const waiting = action.state === 'awaiting_approval';
  const note = confirmation.note?.id === action.id ? confirmation.note.text : '';
  const bad = ENDED_BADLY[action.state];
  const report = typeof action.report === 'string' ? action.report : '';
  return (
    <div className="item card">
      {bad && <><h3 className={`headline ${bad.tone}`}>{bad.title}</h3>{bad.advice && <p>{bad.advice}</p>}</>}
      <div className="row"><strong>{action.target || action.tool}</strong>{bad?.title !== STATES[action.state] && <span className="tag">{STATES[action.state] ?? action.state}</span>}</div>
      <dl className="preview">{action.preview.map(([name, value], i) => <div key={i}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
      {report && !waiting && <p className="report">{report}</p>}
      {waiting && (
        <>
          {action.expires_in_ms > 0 && <p className="small">{timeLeft(action.expires_in_ms)}</p>}
          <div className="buttons decide">
            <button className="primary" disabled={confirmation.open !== null} onClick={() => confirmation.review(action.id)}>Approve…</button>
            <button className="secondary" disabled={confirmation.open !== null} onClick={() => confirmation.reject(action.id)}>Reject</button>
          </div>
        </>
      )}
      {onAskAgain && (action.state === 'expired' || action.state === 'invalidated') && <div className="buttons decide"><button className="primary" onClick={onAskAgain}><RetryIcon />Ask again</button></div>}
      {note && <p role="status">{note}</p>}
    </div>
  );
}
