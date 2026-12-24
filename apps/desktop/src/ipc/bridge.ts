import { invoke, Channel } from '@tauri-apps/api/core';
import type { Activity, Conversation, Conversations, Documents, Endpoint, Evidence, Status, TurnEvent } from './contract.ts';

// The whole surface of the native side, by name. There is deliberately no command that approves.
export const bridge = {
  status: () => invoke<Status>('status'),
  conversations: () => invoke<Conversations>('conversations'),
  openConversation: (id: string) => invoke<Conversation>('conversation_open', { id }),
  newConversation: () => invoke<Conversations>('conversation_new'),
  deleteConversation: (id: string) => invoke<unknown>('conversation_delete', { id }),
  ask(text: string, conversation: string | null, requestId: string, onEvent: (e: TurnEvent) => void) {
    const channel = new Channel<TurnEvent>();
    channel.onmessage = onEvent;
    return invoke<void>('ask', { text, conversation, requestId, onEvent: channel });
  },
  cancel: (requestId: string) => invoke<unknown>('cancel', { requestId }),
  evidence: (taskId: string, chunkId: string) => invoke<Evidence>('evidence', { taskId, chunkId }),
  endpoint: () => invoke<Endpoint>('endpoint'),
  saveEndpoint: (address: string) => invoke<Endpoint>('endpoint_save', { address }),
  documents: () => invoke<Documents>('documents'),
  activity: () => invoke<Activity>('activity'),
  cancelWork: (id: string) => invoke<unknown>('work_cancel', { id }),
  dismissNotice: (id: string) => invoke<unknown>('notice_dismiss', { id }),
  rejectAction: (id: string) => invoke<unknown>('action_reject', { id }),
  /** Opens the native confirmation. The decision is taken there, never here. */
  reviewAction: (id: string) => invoke<{ decision: string; message?: string }>('action_review', { id }),
  /** The same, for something to be remembered, forgotten or scheduled. */
  reviewProposal: (id: string) => invoke<{ decision: string; message?: string }>('consent_review', { id }),
  discardProposal: (id: string) => invoke<unknown>('consent_discard', { id }),
};
