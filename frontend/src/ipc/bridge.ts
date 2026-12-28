import { invoke, Channel } from '@tauri-apps/api/core';
import type { DropEvent, LibraryInfo, MailStatus, ShellChanges, ShellSettings, Activity, Conversation, Conversations, Documents, Endpoint, Evidence, ImportStatus, Models, Reasoning, SavedModel, Readiness, Status, VoiceCommand, VoiceDiagnosis, VoiceState, VoiceTestEvent, TurnEvent } from './contract.ts';

// The whole surface of the native side, by name. There is deliberately no command that approves.
export const bridge = {
  status: () => invoke<Status>('status'),
  /** With `about`, only the chats that hold those words, by title or by what was said. */
  conversations: (about?: string) => invoke<Conversations>('conversations', { about }),
  openConversation: (id: string) => invoke<Conversation>('conversation_open', { id }),
  /** The same turns, leaving the current conversation as it is. */
  readConversation: (id: string) => invoke<Conversation>('conversation_read', { id }),
  newConversation: () => invoke<Conversations>('conversation_new'),
  deleteConversation: (id: string) => invoke<unknown>('conversation_delete', { id }),
  ask(text: string, conversation: string | null, requestId: string, documents: string[], mail: boolean, onEvent: (e: TurnEvent) => void) {
    const channel = new Channel<TurnEvent>();
    channel.onmessage = onEvent;
    return invoke<void>('ask', { text, conversation, requestId, documents, source: mail ? 'mail' : null, onEvent: channel });
  },
  cancel: (requestId: string) => invoke<unknown>('cancel', { requestId }),
  /** What is ticked in a conversation, so that a spoken question keeps to it too. */
  conversationScope: (id: string, documents: string[]) => invoke<unknown>('conversation_scope', { id, documents }),
  evidence: (taskId: string, chunkId: string) => invoke<Evidence>('evidence', { taskId, chunkId }),
  /** Reads, or with a value saves, whether live questions may go to the internet. */
  lookup: (set: boolean | null) => invoke<boolean>('lookup', { set }),
  endpoint: () => invoke<Endpoint>('endpoint'),
  saveEndpoint: (address: string) => invoke<Endpoint>('endpoint_save', { address }),
  models: () => invoke<Models>('models'),
  saveModel: (model: string, reasoning: Reasoning) => invoke<SavedModel>('model_save', { model, reasoning }),
  /** Closes Kivon and its service so that both start again. Only where `models().restart` says so. */
  restart: () => invoke<void>('restart'),
  /** Opens the native file chooser. The page never names a path. */
  importChoose: () => invoke<{ cancelled?: boolean; import_id?: string }>('import_choose'),
  importStatus: (id: string) => invoke<ImportStatus>('import_status', { id }),
  importCancel: (id: string) => invoke<unknown>('import_cancel', { id }),
  /** The confirmation is a native dialog that names the document; the file on disk is never touched. */
  removeDocument: (id: string) => invoke<{ removed: boolean }>('document_remove', { id }),
  voiceState: () => invoke<VoiceState>('voice_state'),
  voiceCommand: (command: VoiceCommand) => invoke<void>('voice_command', { command }),
  voiceDiagnose: () => invoke<VoiceDiagnosis>('voice_diagnose'),
  voiceScope: (documents: string[]) => invoke<void>('voice_scope', { documents }),
  saveVoiceDevices: (mic: string | null, speaker: string | null) => invoke<void>('voice_devices_save', { mic, speaker }),
  startVoice: () => invoke<void>('voice_start'),
  stopVoice: () => invoke<void>('voice_stop'),
  voiceTest(kind: 'mic' | 'speaker', onEvent: (e: VoiceTestEvent) => void) {
    const channel = new Channel<VoiceTestEvent>();
    channel.onmessage = onEvent;
    return invoke<void>('voice_test', { kind, onEvent: channel });
  },
  stopVoiceTest: () => invoke<void>('voice_test_stop'),
  readiness: () => invoke<Readiness>('readiness'),
  documents: (offset = 0) => invoke<Documents>('documents', { offset }),
  /** Every document in a folder picked in the native chooser. */
  importFolder: () => invoke<{ cancelled?: boolean; import_id?: string }>('import_folder'),
  watchDrops(onEvent: (e: DropEvent) => void) {
    const channel = new Channel<DropEvent>();
    channel.onmessage = onEvent;
    return invoke<void>('drop_watch', { onEvent: channel });
  },
  libraryInfo: () => invoke<LibraryInfo>('library_info'),
  libraryOpen: () => invoke<void>('library_open'),
  shellSettings: () => invoke<ShellSettings>('shell_settings'),
  saveShellSettings: (changes: ShellChanges) => invoke<ShellSettings>('shell_settings_save', { changes }),
  mail: () => invoke<MailStatus>('mail_status'),
  /** Opens Google's sign-in page in the person's browser. The address never reaches this page. */
  connectGmail: () => invoke<void>('mail_connect'),
  /** Stops the sign-in open in the browser; the account and a saved sign-in are not touched. */
  cancelGmail: () => invoke<MailStatus>('mail_cancel'),
  disconnectGmail: () => invoke<MailStatus>('mail_disconnect'),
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
