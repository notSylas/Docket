// The shapes that cross from the Rust adapter. Every string in them is untrusted text and is only ever rendered as text.
export interface Citation { label: string; source_display_name: string; chunk_id: string; excerpt?: string; note?: string | null }
export interface TurnRecord {
  id: string; request_id: string; original: string; status: string; answer: string; grounding: string;
  citations?: Citation[]; action?: { task_id?: string | null } | null; revoked?: boolean;
  /** The daemon's closed answer status: complete, partial, clarification_required, insufficient_evidence, unsupported_operation, authorization_failure, cancelled, infrastructure_failure. */
  outcome?: string | null;
  /** Why a document answer is partial or missing: the engine's closed codes, and coverage per file. */
  abstention_reason?: string | null; warning_codes?: string[]; citation_violations?: string[];
  completeness?: { status: string; documents?: { name: string; status: string }[] } | null;
  at_ms?: number;
  /** Not answered because internet lookup is off. Absent when false. */
  lookup_off?: boolean;
  /** It asked to change something and that question is no longer open. */
  settled?: boolean;
  from_rows?: boolean;
  /** How the service handled it. `mail`: asked with Gmail named in the message box. */
  path?: string;
}
export type TurnEvent =
  | { event: 'turn_accepted'; conversation_id?: string; turn_id?: string }
  | { event: 'resolving' | 'proposal' | 'action_finished' }
  | { event: 'action_started'; tool?: string }
  | { event: 'phase'; phase?: string }
  /** The whole reply so far, still being written; an empty string withdraws it. `result` always replaces it. */
  | { event: 'draft'; text?: string }
  | { event: 'result'; turn: TurnRecord; conversation_id?: string }
  | { event: 'error'; error?: { message?: string } };
export interface ConversationInfo { id: string; title: string; turns: number; updated_ms?: number }
export interface Conversations { conversations: ConversationInfo[]; current: string | null }
export interface Conversation { turns: TurnRecord[] }
export interface Status { ready: boolean; problem?: string | null; approvals: boolean; about?: Record<string, unknown> | null; status?: Record<string, unknown> | null }
export interface ActionView {
  id: string; tool: string; state: string; target: string; conversation: string; preview: [string, string][];
  expires_in_ms: number; report?: unknown; simulated?: boolean; created_ms?: number;
}
/** Something to be remembered, forgotten or scheduled, waiting for the native confirmation. */
export interface Proposal { id: string; conversation: string; kind: string; asks: string; expires_in_ms?: number }
export interface Activity {
  memory: {
    records: { id: string; statement: string; current: boolean; provenance: string }[];
    jobs: { id: string; say: string; state: string; open: boolean; next_ms?: number | null }[];
    notices: { id: string; text: string; at_ms: number }[];
    proposals: Proposal[];
  };
  work: { tasks: { id: string; title: string; status: string; state: string }[] };
  actions: { enabled: boolean; actions: ActionView[] };
}
export interface Passage { chunk_id: string; source_display_name: string; text: string; heading?: string; location?: string; page_start?: number; truncated?: boolean }
export interface Evidence { passage?: Passage; context_before?: Passage[]; context_after?: Passage[]; notice?: string; status?: string; message?: string }
/** `saved` is in the provider file; `running` is the address of the service that opened this window, when one did. */
export interface Endpoint { saved: string | null; effective: string; running: string | null; remote: boolean; remote_allowed: boolean; file: string }
export type Reasoning = 'auto' | 'off' | 'low' | 'medium' | 'high';
export interface InstalledModel {
  name: string; size_bytes: number; family: string; parameters: string; quantization: string; context_length: number;
  capabilities: string[]; reasoning_levels: Reasoning[]; can_answer: boolean;
}
/** `GET /v1/models`: `current` is what the running service uses. */
export interface ModelService {
  provider: string; endpoint: string; remote: boolean; reachable: boolean; error: string | null;
  current: { model: string; embed_model: string; reasoning: Reasoning }; models: InstalledModel[];
}
/** What the settings file says, for the service's next start. */
export interface SavedModel { model: string | null; reasoning: string | null; planner: string | null }
/** `restart`: whatever started this window can restart it, so that a saved choice applies at once. */
export interface Models { saved: SavedModel | null; service: ModelService | null; problem: string | null; restart: boolean }
/** The voice program's listening state (voice/LISTENING.md). `running: false` for no file, a stale one or a dead program. */
export interface VoiceTelemetry {
  /** Audio is arriving from the microphone. Absent from an older voice program, and then never shown as listening. */
  capture?: boolean; level_db?: number; output_db?: number; phase?: 'speech' | 'transcribing'; error?: { code: string; message: string };
  /** The last speech recognised: taken as a request, not addressed to Kivon, or nothing intelligible. */
  partial?: string;
  /** A request opened by talking is in progress: pressing again sends it. Absent from an older voice program. */
  ptt?: boolean;
  /** A short sentence worth showing that is not a fault. */
  notice?: string;
  asking?: { proposed: string; other: string | null };
  heard?: { at: number; outcome: 'taken' | 'not_addressed' | 'no_speech'; text: string };
}
export type VoiceState =
  | { running: false; starting?: boolean; started_here?: boolean; problem?: string | null }
  | ({ running: true; started_here?: boolean; state: 'disabled' | 'standby' | 'activated' | 'processing' | 'speaking' | 'interrupting' | 'cancelled'; mode: 'wake' | 'ptt' | 'continuous' | 'off'; continuous_remaining_s: number | null } & VoiceTelemetry);
export interface AudioDevice { id: string; name: string; default: boolean; muted: boolean }
export interface VoiceDiagnosis {
  installed: boolean; problem?: string; audio_server: boolean; microphones: AudioDevice[]; speakers: AudioDevice[];
  components: { id: string; title: string; ok: boolean; detail: string }[]; saved: { mic: string | null; speaker: string | null };
  /** A saved device that is not connected now. */
  missing?: { mic: boolean; speaker: boolean };
}
export type VoiceTestEvent =
  | { event: 'recording'; seconds: number } | { event: 'level' | 'output'; db: number } | { event: 'recorded'; loudest_db: number; quiet: boolean }
  | { event: 'playing'; what?: 'tone' | 'voice' } | { event: 'synthesising' | 'transcribing' | 'done' } | { event: 'transcript'; text: string }
  | { event: 'error'; code: string; message: string } | { event: 'notice'; message: string };
export type VoiceCommand = 'mode wake' | 'mode ptt' | 'mode continuous' | 'mode off' | 'ptt start' | 'ptt hold' | 'ptt end' | 'x' | '1' | '2'
  /** Toggles the microphone mute; the listening mode is kept. */
  | 'm' | 'speak on' | 'speak off';
/** One feature line of `docket models list --json`. */
export interface Feature { id: string; title: string; status: 'ready' | 'needs_install' | 'unknown'; action: string | null }
export interface Readiness { features: Feature[] }
export interface ImportFile { name: string; state: string; message?: string }
export interface ImportStatus { import_id: string; state: string; files: ImportFile[]; message?: string; done: number; total: number }
export interface Documents { documents: { document_id: string; name: string; file_type: string; source_name: string }[]; total: number }
/** Kept and acted on by the window program. */
export interface ShellSettings {
  remember_mode: boolean; start_voice: boolean; speak_replies: boolean; diagnostic_log: boolean; notify_sound: boolean;
  voice: string; voices: string[]; speed: number; volume: number; zoom: number;
}
export type ShellChanges = Partial<Omit<ShellSettings, 'voices'>>;
/** What happened to something dragged onto the window. The page is never told a path. */
export type DropEvent = { event: 'over' | 'left' } | { event: 'started'; import: { cancelled?: boolean; import_id?: string } } | { event: 'failed'; message: string };
export interface LibraryInfo { folder: string; exists: boolean }
/** Gmail as the service holds it (`GET /v1/kernel/mail`). `remembered`: the sign-in is kept for the next start. */
export interface GmailConnection { configured: boolean; connected: boolean; connecting: boolean; restoring: boolean; account: string | null; error: string | null; remembered: boolean }
export interface MailStatus { selected?: string; gmail_connection?: GmailConnection }
