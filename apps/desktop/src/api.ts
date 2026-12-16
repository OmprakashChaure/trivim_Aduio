import { invoke } from '@tauri-apps/api/core';

export type Source = 'file' | 'microphone' | 'system' | 'combined';
export type Recording = {
  id: string;
  title: string;
  source_type: Source;
  status: string;
  original_filename: string | null;
  created_at: string;
  duration_ms: number | null;
  /** From the latest transcription. Only lists carry it. */
  model?: string | null;
};
export type Job = {
  id: string;
  status: 'queued' | 'preparing' | 'transcribing' | 'completed' | 'failed' | 'cancelled';
  mode: 'file' | 'stream';
  progress_value: number | null;
  error_message_safe: string | null;
};
export type Segment = { id: string; text: string; start_ms: number | null; end_ms: number | null; speaker: string | null; source: CaptureSource | null };
export type Transcript = {
  id: string;
  text: string;
  language: string | null;
  model: string | null;
  revision: number;
  created_at: string;
  updated_at: string;
  segments: Segment[];
};
export type TranscriptVersion = { id: string; created_at: string; provider_key: string | null; model: string | null };
export type SearchHit = { transcript_id: string; recording_id: string; title: string; created_at: string; snippet: string; start_ms: number | null };
export type ExportFormat = 'txt' | 'docx' | 'pdf' | 'srt' | 'vtt';
export type Languages = string[] | 'provider-defined';
export type Provider = {
  key: string;
  name: string;
  model: string;
  live_model: string | null;
  credential_label: string;
  credential_testable: boolean;
  configured: boolean;
  capabilities: {
    streaming_transcription: boolean;
    /** For files. Live text has its own. */
    diarization: boolean;
    live_diarization: boolean;
    segment_timestamps: boolean;
    supported_languages: Languages;
    live_languages: Languages;
    max_duration_seconds: number | null;
  };
};
export type CaptureSource = 'microphone' | 'system';
export type CaptureMode = CaptureSource | 'combined';
export type Device = { id: string; source: CaptureSource; is_default: boolean };
export type MicrophoneTest = {
  device: string;
  running: boolean;
  /** The loudest moment since the last answer, from 0 to 1. */
  level: number;
  heard: boolean;
  captured_ms: number;
  problem: string | null;
};
export type Capture = {
  recording_id: string;
  title: string;
  mode: CaptureMode;
  paused: boolean;
  stopping: boolean;
  elapsed_ms: number;
  devices: Partial<Record<CaptureSource, string>>;
  provider: string | null;
};
export type CaptureRequest = {
  mode: CaptureMode;
  microphone: string | null;
  output_device: string | null;
  provider: string | null;
  language: string | null;
  diarize: boolean;
  upload_confirmed: boolean;
};
export type CaptureEvent = { recording_id: string; event_id: number } & (
  | (Capture & { type: 'capture.started'; segments?: Segment[] })
  | { type: 'audio.level'; levels: Partial<Record<CaptureSource, number>>; elapsed_ms: number; microphone_problem: string | null }
  | { type: 'transcript.partial'; source: CaptureSource; text: string; start_ms: number; end_ms: number }
  | { type: 'transcript.segment_final'; id: string | null; source: CaptureSource; speaker: string | null; text: string; start_ms: number; end_ms: number }
  | { type: 'provider.warning'; code: string; message: string }
  | { type: 'capture.paused' | 'capture.resumed'; elapsed_ms: number }
  | { type: 'capture.stopped'; reason: string | null }
);
export type RecordingDetail = Recording & {
  job: Job | null;
  transcript: Transcript | null;
  media_path: string | null;
  media_available: boolean;
  size_bytes: number | null;
  transcripts: TranscriptVersion[];
  tracks: { source_type: string; codec: string; sample_rate: number; channels: number }[];
  metadata: {
    audio_codec?: string;
    channels?: number | null;
    sample_rate?: number | null;
    devices?: Partial<Record<CaptureSource, string>>;
    gaps?: { kind: string; at_ms: number; length_ms: number }[];
    warnings?: string[];
    stopped_early?: string;
  };
};
export type Summary = { recordings: number; duration_ms: number };
export type Settings = { close_to_tray: boolean; microphone: string | null; output_device: string | null };
export type Diagnostics = {
  version: string;
  sqlite_version: string;
  schema_version: number;
  ffprobe_version: string | null;
  data_dir: string;
  database_path: string;
  logs_dir: string;
  free_bytes: number;
  microphones: number;
  output_devices: number;
  configured_providers: string[] | null;
};
export type RecordingFilter = { q?: string; source?: string; status?: string; provider?: string; since?: string; sort?: string; offset?: number; limit?: number };

export const PAGE_SIZE = 200;

/** The local service could not be reached at all, as opposed to refusing a request. */
export class ServiceUnavailable extends Error {
  constructor() {
    super('The local service stopped responding.');
  }
}

export type Api = ReturnType<typeof createApi>;

function createApi(port: number, token: string) {
  async function request<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
    let response: Response;
    try {
      response = await fetch(`http://127.0.0.1:${port}${path}`, {
        method,
        headers: { 'Content-Type': 'application/json', 'X-Trivim-Token': token },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new ServiceUnavailable();
    }
    if (!response.ok) {
      const failure = await response.json().catch(() => null);
      throw new Error(failure?.error?.message ?? `The request failed (${response.status}).`);
    }
    return response.status === 204 ? (undefined as T) : response.json();
  }

  return {
    health: () => request<{ status: string }>('/health'),
    recordings: ({ offset = 0, limit = PAGE_SIZE, ...filters }: RecordingFilter = {}) => {
      const params = new URLSearchParams({ offset: String(offset), limit: String(limit) });
      for (const [name, value] of Object.entries(filters)) if (value) params.set(name, value);
      return request<Recording[]>(`/api/v1/recordings?${params}`);
    },
    summary: () => request<Summary>('/api/v1/recordings/summary'),
    recording: (id: string) => request<RecordingDetail>(`/api/v1/recordings/${id}`),
    importFile: (path: string) => request<{ recording_id: string; title: string }>('/api/v1/recordings/import', 'POST', { path }),
    deleteRecording: (id: string) => request<void>(`/api/v1/recordings/${id}`, 'DELETE'),
    deleteAudio: (id: string) => request<void>(`/api/v1/recordings/${id}/media`, 'DELETE'),
    /** An address the audio player can open. `converted` asks for a copy it is sure to understand. */
    playbackUrl: async (id: string, converted: boolean) =>
      `http://127.0.0.1:${port}${(await request<{ path: string }>(`/api/v1/recordings/${id}/playback?converted=${converted}`, 'POST')).path}`,
    transcript: (id: string) => request<Transcript>(`/api/v1/transcripts/${id}`),
    searchTranscripts: (q: string) => request<SearchHit[]>(`/api/v1/transcripts/search?${new URLSearchParams({ q })}`),
    saveTranscript: (id: string, revision: number, edit: { text: string } | { segments: { id: string; text: string }[] }) =>
      request<Transcript>(`/api/v1/transcripts/${id}`, 'PUT', { revision, ...edit }),
    revisions: (id: string) => request<{ revision: number; created_at: string }[]>(`/api/v1/transcripts/${id}/revisions`),
    restoreTranscript: (id: string, revision: number, restore: number) =>
      request<Transcript>(`/api/v1/transcripts/${id}/restore`, 'POST', { revision, restore }),
    deleteTranscript: (id: string) => request<void>(`/api/v1/transcripts/${id}`, 'DELETE'),
    exportTranscript: (id: string, format: ExportFormat, path: string, options: { timestamps: boolean; speakers: boolean }) =>
      request<{ path: string; omitted_segments: number }>(`/api/v1/transcripts/${id}/export`, 'POST', { format, path, ...options }),
    devices: () => request<Device[]>('/api/v1/devices'),
    startMicrophoneTest: (microphone: string | null) => request<MicrophoneTest>('/api/v1/microphone-test', 'POST', { microphone }),
    microphoneTest: () => request<MicrophoneTest>('/api/v1/microphone-test'),
    stopMicrophoneTest: () => request<MicrophoneTest>('/api/v1/microphone-test', 'DELETE'),
    currentCapture: () => request<Capture | null>('/api/v1/capture'),
    /** With a provider, call only after the user has agreed to the upload. */
    startCapture: (options: CaptureRequest) => request<Capture>('/api/v1/capture/start', 'POST', options),
    controlCapture: (id: string, action: 'stop' | 'pause' | 'resume') => request<unknown>(`/api/v1/capture/${id}/${action}`, 'POST'),
    captureEvents: (id: string) => {
      const socket = new WebSocket(`ws://127.0.0.1:${port}/api/v1/capture/${id}/events`);
      socket.addEventListener('open', () => socket.send(token));
      return socket;
    },
    providers: () => request<Provider[]>('/api/v1/providers'),
    saveCredential: (provider: string, secret: string) => request<void>(`/api/v1/providers/${provider}/credentials`, 'PUT', { api_key: secret }),
    deleteCredential: (provider: string) => request<void>(`/api/v1/providers/${provider}/credentials`, 'DELETE'),
    testProvider: (provider: string) => request<void>(`/api/v1/providers/${provider}/test`, 'POST'),
    /** Call only after the user has agreed to this upload. */
    transcribe: (id: string, provider: string, language: string | null, diarize: boolean) =>
      request<Job>(`/api/v1/recordings/${id}/transcribe`, 'POST', { provider, language, diarize, upload_confirmed: true }),
    cancelJob: (id: string) => request<Job>(`/api/v1/jobs/${id}/cancel`, 'POST'),
    settings: () => request<Settings>('/api/v1/settings'),
    saveSettings: (settings: Settings) => request<Settings>('/api/v1/settings', 'PUT', settings),
    diagnostics: () => request<Diagnostics>('/api/v1/diagnostics'),
  };
}

/** Starts the local service if needed and returns a client for it. */
export async function connect(): Promise<Api> {
  const { port, token } = await invoke<{ port: number; token: string }>('connect_backend');
  const api = createApi(port, token);
  await api.health();
  return api;
}
