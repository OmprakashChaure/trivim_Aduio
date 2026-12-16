import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, test, vi } from 'vitest';
import type { Api, Capture, Device, Provider, RecordingDetail, Segment, Transcript } from '../src/api';
import { formatDuration } from '../src/format';
import { applyEvent, type LiveState } from '../src/useCapture';
import { CaptureRunning, CaptureSetup } from '../src/views/LiveCapture';
import { abilities, Providers } from '../src/views/Providers';
import { TranscriptEditor } from '../src/views/TranscriptEditor';
import { TranscriptPanel } from '../src/views/TranscriptPanel';

const save = vi.hoisted(() => vi.fn());
vi.mock('@tauri-apps/plugin-dialog', () => ({ save, open: vi.fn() }));
vi.mock('@tauri-apps/plugin-opener', () => ({ revealItemInDir: vi.fn(), openUrl: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke: vi.fn(async () => undefined) }));

const SECRET = 'test-THIS-IS-NOT-A-REAL-KEY-0123456789';
const provider = (key: string, name: string, configured: boolean, live: boolean, diarization = false): Provider => ({
  key, name, model: `${key}-file`, live_model: live ? `${key}-live` : null, credential_label: 'API key', credential_testable: key !== 'sarvam', configured,
  capabilities: {
    streaming_transcription: live, diarization, live_diarization: live && diarization, segment_timestamps: diarization, supported_languages: ['en', 'hi'],
    live_languages: live ? ['hi'] : [], max_duration_seconds: null,
  },
});
const PROVIDERS = [provider('openai', 'OpenAI', true, true), provider('deepgram', 'Deepgram', false, true, true), provider('sarvam', 'Sarvam AI', true, false)];
const MIC: Device = { id: 'Desk microphone', source: 'microphone', is_default: true };
const SPEAKERS: Device = { id: 'Speakers', source: 'system', is_default: true };
const segment = (id: string, text: string, start: number | null, extra: Partial<Segment> = {}): Segment =>
  ({ id, text, start_ms: start, end_ms: start === null ? null : start + 1000, speaker: null, source: null, ...extra });

const fake = (methods: Partial<Record<keyof Api, unknown>>) => ({
  providers: async () => PROVIDERS, devices: async () => [MIC, SPEAKERS], revisions: async () => [], playbackUrl: async () => 'http://127.0.0.1/playback/x', ...methods,
}) as unknown as Api;

beforeEach(() => { save.mockReset(); });

// Live capture

const capture: Capture = { recording_id: 'r', title: 'Microphone recording', mode: 'combined', paused: false, stopping: false, elapsed_ms: 0, devices: { microphone: 'Desk microphone' }, provider: 'OpenAI' };
const empty: LiveState = { capture, segments: [], partials: {}, levels: {}, warnings: [], microphoneProblem: null };
const base = { recording_id: 'r', event_id: 1 };

test('interim text is replaced and final text is kept in time order', () => {
  const final = { ...base, type: 'transcript.segment_final', source: 'microphone', speaker: null, end_ms: 9 } as const;
  let state = applyEvent(empty, { ...base, type: 'transcript.partial', source: 'microphone', text: 'नम', start_ms: 0, end_ms: 1 });
  state = applyEvent(state, { ...base, type: 'transcript.partial', source: 'microphone', text: 'नमस्ते', start_ms: 0, end_ms: 1 });
  expect(state.partials.microphone).toBe('नमस्ते');
  state = applyEvent(state, { ...final, id: 'b', text: 'Second', start_ms: 5000, speaker: 'Speaker 2' });
  state = applyEvent(state, { ...final, id: 'a', text: 'First', start_ms: 100, source: 'system' });
  state = applyEvent(state, { ...final, id: 'a', text: 'First', start_ms: 100, source: 'system' });
  state = applyEvent(state, { ...final, id: null, text: '', start_ms: 200 });
  expect(state.segments.map((item) => item.text)).toEqual(['First', 'Second']);
  expect(state.segments.map((item) => item.speaker)).toEqual([null, 'Speaker 2']);
  expect(state.partials.microphone).toBe('');
});

test('live text needs agreement, and recording alone does not', async () => {
  const user = userEvent.setup();
  const onStart = vi.fn(async () => undefined);
  render(<CaptureSetup api={fake({})} settings={{ close_to_tray: true, microphone: null, output_device: 'Unplugged' }} onStart={onStart} onError={vi.fn()} onProviders={vi.fn()} />);
  const live = await screen.findByLabelText('Live text');
  await waitFor(() => expect(live).toHaveValue('openai'));
  expect(within(live).getByRole('option', { name: 'Sarvam AI (files only)' })).toBeDisabled();
  expect(within(live).getByRole('option', { name: 'Deepgram (no key saved)' })).toBeDisabled();
  await user.click(screen.getByRole('radio', { name: 'Both together' }));
  await user.click(screen.getByRole('button', { name: 'Start recording' }));
  expect(onStart).not.toHaveBeenCalled();
  expect(screen.getByText(/you authorize uploading this audio to the selected provider.*charges for both/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Send and record' }));
  expect(onStart).toHaveBeenLastCalledWith({ mode: 'combined', microphone: null, output_device: null, provider: 'openai', language: null, diarize: false, upload_confirmed: true });
});

test('speaker labels are offered for live text only where the provider has them', async () => {
  const user = userEvent.setup();
  const onStart = vi.fn(async () => undefined);
  const ready = [PROVIDERS[0], { ...PROVIDERS[1], configured: true }];
  render(<CaptureSetup api={fake({ providers: async () => ready })} settings={{ close_to_tray: true, microphone: null, output_device: null }} onStart={onStart} onError={vi.fn()} onProviders={vi.fn()} />);
  const live = await screen.findByLabelText('Live text');
  await waitFor(() => expect(live).toHaveValue('openai'));
  expect(screen.queryByLabelText('Label speakers')).not.toBeInTheDocument();
  await user.selectOptions(live, 'deepgram');
  await user.click(screen.getByLabelText('Label speakers'));
  await user.click(screen.getByRole('button', { name: 'Start recording' }));
  expect(screen.getByText(/Deepgram charges extra for labelling speakers/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Send and record' }));
  expect(onStart).toHaveBeenLastCalledWith(expect.objectContaining({ provider: 'deepgram', diarize: true }));
});

test('live text and the editor show each speaker', () => {
  const said = [segment('a', 'Ready?', 0, { source: 'system', speaker: 'Speaker 1' }), segment('b', 'Yes.', 1000, { source: 'system', speaker: 'Speaker 2' })];
  render(<CaptureRunning live={{ ...empty, segments: said }} stopping={false} onPause={vi.fn()} onStop={vi.fn()} />);
  expect(screen.getByText('Ready?', { exact: false }).closest('p')).toHaveTextContent('0:00 · Speaker 1');
  expect(screen.getByText('Yes.', { exact: false }).closest('p')).toHaveTextContent('0:01 · Speaker 2');
  render(<TranscriptEditor api={fake({})} recording={recording} initial={{ ...transcript, segments: said }} startAt={null} onDirty={vi.fn()} onDeleted={vi.fn()} />);
  expect([screen.getByText('Speaker 1').tagName, screen.getByText('Speaker 2').tagName]).toEqual(['STRONG', 'STRONG']);
});

test('a failed start is shown and can be tried again', async () => {
  const user = userEvent.setup();
  const onStart = vi.fn().mockRejectedValueOnce(new Error('Desk microphone could not be opened.')).mockResolvedValue(undefined);
  render(<CaptureSetup api={fake({ providers: async () => [] })} settings={{ close_to_tray: true, microphone: 'Desk microphone', output_device: null }} onStart={onStart} onError={vi.fn()} onProviders={vi.fn()} />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Start recording' })).toBeEnabled());
  await user.click(screen.getByRole('button', { name: 'Start recording' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('could not be opened');
  await user.click(screen.getByRole('button', { name: 'Start recording' }));
  expect(onStart).toHaveBeenLastCalledWith(expect.objectContaining({ microphone: 'Desk microphone', provider: null, upload_confirmed: false }));
});

test('without a microphone the page says so and offers system audio', async () => {
  const user = userEvent.setup();
  render(<CaptureSetup api={fake({ devices: async () => [SPEAKERS] })} settings={{ close_to_tray: true, microphone: null, output_device: null }} onStart={vi.fn()} onError={vi.fn()} onProviders={vi.fn()} />);
  await waitFor(() => expect(screen.getByRole('radio', { name: 'System audio' })).toBeChecked());
  await user.click(screen.getByRole('radio', { name: 'Microphone' }));
  expect(screen.getByRole('alert')).toHaveTextContent('no microphone');
  expect(screen.getByRole('button', { name: 'Start recording' })).toBeDisabled();
});

test('the microphone test shows what is heard, and what to do when nothing is', async () => {
  const user = userEvent.setup();
  const heard = { device: 'Desk microphone', running: true, level: 0.25, heard: true, captured_ms: 2000, problem: null as string | null };
  const startMicrophoneTest = vi.fn(async () => ({ ...heard, level: 0, heard: false, captured_ms: 0 }));
  const stopMicrophoneTest = vi.fn(async () => ({ ...heard, running: false }));
  const api = fake({ startMicrophoneTest, stopMicrophoneTest, microphoneTest: async () => heard });
  const page = render(<CaptureSetup api={api} settings={{ close_to_tray: true, microphone: null, output_device: null }} onStart={vi.fn()} onError={vi.fn()} onProviders={vi.fn()} />);
  expect(await screen.findByRole('option', { name: 'Windows default (Desk microphone)' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Test microphone' }));
  expect(startMicrophoneTest).toHaveBeenCalledWith(null);
  expect(await screen.findByText('Trivim hears Desk microphone.')).toBeInTheDocument();
  expect(screen.getByLabelText('Microphone test level')).toHaveAttribute('value', '0.5');
  await user.click(screen.getByRole('button', { name: 'Stop test' }));
  expect(await screen.findByText(/Desk microphone works\. 0:02 of audio arrived/)).toBeInTheDocument();
  stopMicrophoneTest.mockResolvedValueOnce({ ...heard, running: false, heard: false, problem: 'No sound is coming from Desk microphone.' });
  await user.click(screen.getByRole('button', { name: 'Test microphone' }));
  await user.click(await screen.findByRole('button', { name: 'Stop test' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('No sound is coming from');
  startMicrophoneTest.mockRejectedValueOnce(new Error('Windows is set to keep desktop apps from using the microphone.'));
  await user.click(screen.getByRole('button', { name: 'Test microphone' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Windows is set to keep');
  stopMicrophoneTest.mockClear();
  await user.click(screen.getByRole('button', { name: 'Test microphone' }));
  await screen.findByRole('button', { name: 'Stop test' });
  page.unmount();
  expect(stopMicrophoneTest).toHaveBeenCalledOnce();
});

test('a microphone connected later is found without restarting', async () => {
  const user = userEvent.setup();
  const devices = vi.fn(async () => [SPEAKERS]);
  render(<CaptureSetup api={fake({ devices })} settings={{ close_to_tray: true, microphone: null, output_device: null }} onStart={vi.fn()} onError={vi.fn()} onProviders={vi.fn()} />);
  await waitFor(() => expect(screen.getByRole('radio', { name: 'System audio' })).toBeChecked());
  await user.click(screen.getByRole('radio', { name: 'Microphone' }));
  devices.mockResolvedValue([MIC, SPEAKERS]);
  await user.click(screen.getByRole('button', { name: 'Look again' }));
  expect(await screen.findByRole('option', { name: 'Desk microphone' })).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('a silent microphone is reported while recording, until it is heard', () => {
  const level = { ...base, type: 'audio.level', levels: { microphone: 0 }, elapsed_ms: 9000 } as const;
  const silent = applyEvent(empty, { ...level, microphone_problem: 'No sound is coming from Desk microphone.' });
  const { rerender } = render(<CaptureRunning live={silent} stopping={false} onPause={vi.fn()} onStop={vi.fn()} />);
  expect(screen.getByRole('alert')).toHaveTextContent('No sound is coming from Desk microphone.');
  rerender(<CaptureRunning live={applyEvent(silent, { ...level, microphone_problem: null })} stopping={false} onPause={vi.fn()} onStop={vi.fn()} />);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('a running recording shows its state, sources and interim text', () => {
  const state: LiveState = { ...empty, capture: { ...capture, elapsed_ms: 61_900 }, segments: [segment('a', 'Hello.', 0, { source: 'system' })], partials: { microphone: 'thin' }, warnings: ['Reconnecting.'] };
  render(<CaptureRunning live={state} stopping={false} onPause={vi.fn()} onStop={vi.fn()} />);
  expect(screen.getByRole('status')).toHaveTextContent('Recording');
  expect(screen.getByText('1:01')).toBeInTheDocument();
  expect(screen.getByText('thin').closest('p')).toHaveClass('interim');
  expect(screen.getByText('Hello.').closest('p')).not.toHaveClass('interim');
  expect(screen.getByRole('alert')).toHaveTextContent('Reconnecting.');
});

test('times', () => {
  expect([formatDuration(59_999), formatDuration(3_725_000), formatDuration(null)]).toEqual(['0:59', '1:02:05', '–']);
});

// Transcripts

const transcript: Transcript = {
  id: 't', text: 'Hello there.\n\nनमस्ते', language: 'en,hi', model: 'nova-3', revision: 1, created_at: '2026-12-16T10:00:00Z', updated_at: '2026-12-16T10:00:00Z',
  segments: [segment('s1', 'Hello there.', 0, { speaker: 'Speaker 1' }), segment('s2', 'नमस्ते', 2000, { speaker: 'Speaker 2' })],
};
const recording = {
  id: 'r', title: 'Budget: Q3/Q4', source_type: 'file', status: 'transcribed', original_filename: 'a.mp3', created_at: '2026-12-16T10:00:00Z', duration_ms: 4000,
  media_path: 'x', media_available: true, size_bytes: 1, job: null, transcript, transcripts: [], tracks: [], metadata: {},
} as RecordingDetail;

test('corrections are saved by segment with the version they were based on', async () => {
  const user = userEvent.setup();
  const onDirty = vi.fn();
  const saveTranscript = vi.fn(async (_id: string, revision: number, edit: { segments: { id: string; text: string }[] }) => (
    { ...transcript, revision: revision + 1, segments: transcript.segments.map((item, index) => ({ ...item, text: edit.segments[index].text })) }));
  render(<TranscriptEditor api={fake({ saveTranscript })} recording={recording} initial={transcript} startAt={null} onDirty={onDirty} onDeleted={vi.fn()} />);
  const box = screen.getByRole('textbox', { name: 'Text at 0:00' });
  await user.type(box, '!');
  expect(onDirty).toHaveBeenLastCalledWith(true);
  await user.type(box, '{Backspace}');
  expect(onDirty).toHaveBeenLastCalledWith(false);
  await user.type(box, '!');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(saveTranscript).toHaveBeenCalledWith('t', 1, { segments: [{ id: 's1', text: 'Hello there.!' }, { id: 's2', text: 'नमस्ते' }] });
  expect(await screen.findByText(/Version 2/)).toBeInTheDocument();
  expect(onDirty).toHaveBeenLastCalledWith(false);
});

test('a failed save keeps the correction on screen', async () => {
  const user = userEvent.setup();
  render(<TranscriptEditor api={fake({ saveTranscript: async () => { throw new Error('This transcript was changed.'); } })} recording={recording} initial={transcript} startAt={null} onDirty={vi.fn()} onDeleted={vi.fn()} />);
  await user.type(screen.getByRole('textbox', { name: 'Text at 0:00' }), '?');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('was changed');
  expect(screen.getByRole('textbox', { name: 'Text at 0:00' })).toHaveValue('Hello there.?');
});

test('playback follows the text, and falls back once to a converted copy', async () => {
  const user = userEvent.setup();
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockReturnValue(undefined);
  const playbackUrl = vi.fn(async (_id: string, converted: boolean) => `http://127.0.0.1/playback/${converted ? 'copy' : 'original'}`);
  render(<TranscriptEditor api={fake({ playbackUrl })} recording={recording} initial={transcript} startAt={null} onDirty={vi.fn()} onDeleted={vi.fn()} />);
  const player = screen.getByLabelText<HTMLAudioElement>('Recording');
  await waitFor(() => expect(player.src).toMatch(/original$/));
  await user.click(screen.getByRole('button', { name: 'Play from 0:02' }));
  expect(player.currentTime).toBe(2);
  expect(play).toHaveBeenCalled();
  player.dispatchEvent(new Event('timeupdate'));
  await waitFor(() => expect(screen.getByRole('textbox', { name: 'Text at 0:02' }).closest('li')).toHaveClass('playing'));
  player.dispatchEvent(new Event('error'));
  await waitFor(() => expect(player.src).toMatch(/copy$/));
  player.dispatchEvent(new Event('error'));
  expect(await screen.findByRole('alert')).toHaveTextContent('could not be played');
  expect(playbackUrl).toHaveBeenCalledTimes(2);
});

test('text without timestamps cannot become subtitles, and says why', () => {
  render(<TranscriptEditor api={fake({})} recording={recording} initial={{ ...transcript, segments: [] }} startAt={null} onDirty={vi.fn()} onDeleted={vi.fn()} />);
  expect(screen.getByText(/returned no timestamps or speakers/)).toBeInTheDocument();
  expect(screen.getByRole('option', { name: 'Subtitles (SRT)' })).toBeDisabled();
  expect(screen.getByRole('textbox', { name: 'Transcript text' })).toHaveValue(transcript.text);
});

test('export uses a safe file name and reports what was left out', async () => {
  const user = userEvent.setup();
  save.mockResolvedValueOnce(null).mockResolvedValueOnce('C:\\out\\a.srt');
  const exportTranscript = vi.fn(async () => ({ path: 'C:\\out\\a.srt', omitted_segments: 2 }));
  render(<TranscriptEditor api={fake({ exportTranscript })} recording={recording} initial={transcript} startAt={null} onDirty={vi.fn()} onDeleted={vi.fn()} />);
  await user.selectOptions(screen.getByLabelText('Export as'), 'srt');
  await user.click(screen.getByRole('button', { name: 'Export' }));
  expect(save).toHaveBeenCalledWith(expect.objectContaining({ defaultPath: 'Budget  Q3 Q4.srt' }));
  expect(exportTranscript).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', { name: 'Export' }));
  expect(await screen.findByText(/no timestamps: 2/)).toBeInTheDocument();
});

test('an upload happens only after the agreement, with options the provider has', async () => {
  const user = userEvent.setup();
  const transcribe = vi.fn(async () => undefined);
  const ready = [PROVIDERS[0], { ...PROVIDERS[1], configured: true }];
  render(<TranscriptPanel api={fake({ transcribe, providers: async () => ready })} recording={{ ...recording, transcript: null }} startAt={null} onUnsaved={vi.fn()} onRefresh={async () => undefined} onError={vi.fn()} onProviders={vi.fn()} />);
  await user.click(await screen.findByRole('button', { name: 'Transcribe' }));
  expect(screen.getByText('This recording will be sent to OpenAI for transcription. By continuing, you authorize uploading this audio to the selected provider.')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(transcribe).not.toHaveBeenCalled();
  expect(screen.queryByLabelText('Label speakers')).not.toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Provider'), 'deepgram');
  await user.click(screen.getByLabelText('Label speakers'));
  await user.click(screen.getByRole('button', { name: 'Transcribe' }));
  await user.click(screen.getByRole('button', { name: 'Upload and transcribe' }));
  expect(transcribe).toHaveBeenCalledWith('r', 'deepgram', null, true);
});

// Providers

test('a key leaves the page as soon as it is saved', async () => {
  const user = userEvent.setup();
  const saveCredential = vi.fn(async () => undefined);
  const testProvider = vi.fn(async () => undefined);
  render(<Providers api={fake({ saveCredential, testProvider })} onError={vi.fn()} />);
  const card = (await screen.findByRole('heading', { name: 'Deepgram' })).closest('section')!;
  await user.type(within(card).getByLabelText('API key'), SECRET);
  await user.click(within(card).getByRole('button', { name: 'Save key' }));
  expect(saveCredential).toHaveBeenCalledWith('deepgram', SECRET);
  expect(await within(card).findByText('Connected. Deepgram accepted the key.')).toBeInTheDocument();
  expect(within(card).getByLabelText('API key')).toHaveValue('');
  expect(document.body.innerHTML + JSON.stringify(localStorage)).not.toContain(SECRET);
  const sarvam = screen.getByRole('heading', { name: 'Sarvam AI' }).closest('section')!;
  expect(within(sarvam).queryByRole('button', { name: 'Test connection' })).not.toBeInTheDocument();
});

test('abilities repeat what the service declares', () => {
  expect(Object.fromEntries(abilities(PROVIDERS[1]))['Speaker labels']).toBe('Files and live text');
  const facts = Object.fromEntries(abilities(PROVIDERS[2]));
  expect(facts).toMatchObject({ 'Live text': 'Not available', Timestamps: 'No', 'Speaker labels': 'No', Languages: 'English, Hindi' });
});
