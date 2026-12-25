import type { ActionView } from '../ipc/contract.ts';
import { timeLeft } from '../state/when.ts';
import type { Confirmation } from './SecureConfirmationBridge.ts';

const STATES: Record<string, string> = {
  awaiting_approval: 'Waiting for your approval', approved: 'Approved', executing: 'Carrying out', verifying: 'Checking', succeeded: 'Done and checked',
  failed: 'Failed', rejected: 'Rejected', expired: 'Expired', invalidated: 'No longer valid', cancelled: 'Cancelled', denied: 'Not permitted',
  unknown_outcome: 'Outcome unknown', reconciled: 'Checked',
};

export function ActionPreview({ action, confirmation }: { action: ActionView; confirmation: Confirmation }) {
  const waiting = action.state === 'awaiting_approval';
  const note = confirmation.note?.id === action.id ? confirmation.note.text : '';
  return (
    <div className="item">
      <div className="row"><strong>{action.target || action.tool}</strong><span className="tag">{STATES[action.state] ?? action.state}</span></div>
      <dl className="preview">{action.preview.map(([name, value], i) => <div key={i}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
      {waiting && (
        <>
          {action.expires_in_ms > 0 && <p className="small">{timeLeft(action.expires_in_ms)}</p>}
          <div className="buttons">
            <button className="primary" disabled={confirmation.open !== null} onClick={() => confirmation.review(action.id)}>Approve…</button>
            <button className="secondary" disabled={confirmation.open !== null} onClick={() => confirmation.reject(action.id)}>Reject</button>
          </div>
        </>
      )}
      {note && <p>{note}</p>}
    </div>
  );
}
