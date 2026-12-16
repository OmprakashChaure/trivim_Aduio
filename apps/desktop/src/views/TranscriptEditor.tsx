import { useEffect, useMemo, useRef, useState, type RefObject } from 'react';
import { save } from '@tauri-apps/plugin-dialog';
import { revealItemInDir } from '@tauri-apps/plugin-opener';
import type { Api, ExportFormat, RecordingDetail, Segment, Transcript } from '../api';
import { ConfirmDialog } from '../components';
import { errorText, formatDate, formatDuration, languageName, speakerOf } from '../format';

const FORMATS: Record<ExportFormat, string> = { txt: 'Text (TXT)', docx: 'Word (DOCX)', pdf: 'PDF', srt: 'Subtitles (SRT)', vtt: 'Subtitles (VTT)' };
const isSubtitle = (format: ExportFormat) => format === 'srt' || format === 'vtt';
const isTimed = (segment: Segment) => segment.start_ms !== null && segment.end_ms !== null;

type Message = { text: string; error: boolean; path?: string } | null;
type Props = {
  api: Api;
  recording: RecordingDetail;
  initial: Transcript;
  startAt: number | null;
  onDirty: (dirty: boolean) => void;
  onDeleted: () => void;
};

export function TranscriptEditor({ api, recording, initial, startAt, onDirty, onDeleted }: Props) {
  const [transcript, setTranscript] = useState(initial);
  // Only what differs from the saved transcript, by segment id. '' stands for the whole text.
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [revisions, setRevisions] = useState<{ revision: number }[]>([]);
  const [restoreTo, setRestoreTo] = useState('');
  const [format, setFormat] = useState<ExportFormat>('docx');
  const [options, setOptions] = useState({ timestamps: false, speakers: true });
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [message, setMessage] = useState<Message>(null);
  const [time, setTime] = useState(-1);
  const player = useRef<HTMLAudioElement>(null);

  const { segments } = transcript;
  const timed = segments.some(isTimed);
  const labelled = segments.some((segment) => speakerOf(segment) !== null);
  const dirty = Object.keys(edits).length > 0;
  const playing = useMemo(
    () => segments.find((segment) => isTimed(segment) && time >= segment.start_ms! && time < segment.end_ms!)?.id,
    [segments, time],
  );

  useEffect(() => { onDirty(dirty); return () => onDirty(false); }, [dirty, onDirty]);
  useEffect(() => {
    let active = true;
    api.revisions(transcript.id).then((found) => { if (active) setRevisions(found); }).catch(() => undefined);
    return () => { active = false; };
  }, [api, transcript]);

  function change(id: string, text: string, saved: string) {
    setEdits(({ [id]: _, ...rest }) => (text === saved ? rest : { ...rest, [id]: text }));
  }

  async function perform(action: () => Promise<Message>) {
    setBusy(true);
    setMessage(null);
    try {
      setMessage(await action());
    } catch (error) {
      setMessage({ text: errorText(error), error: true });
    } finally {
      setBusy(false);
    }
  }

  const adopt = (next: Transcript) => { setTranscript(next); setEdits({}); };
  const saveEdits = async () => {
    adopt(await api.saveTranscript(transcript.id, transcript.revision, segments.length
      ? { segments: segments.map(({ id, text }) => ({ id, text: edits[id] ?? text })) }
      : { text: edits[''] }));
  };
  const onSave = () => perform(async () => { await saveEdits(); return { text: 'Saved.', error: false }; });
  const onRestore = () => perform(async () => {
    adopt(await api.restoreTranscript(transcript.id, transcript.revision, Number(restoreTo)));
    setRestoreTo('');
    return { text: 'The earlier version is back. The version it replaced is kept too.', error: false };
  });
  const onExport = () => perform(async () => {
    const name = recording.title.replace(/[<>:"/\\|?*]/g, ' ').trim() || 'Transcript';
    const path = await save({ title: 'Export transcript', defaultPath: `${name}.${format}`, filters: [{ name: FORMATS[format], extensions: [format] }] });
    if (!path) return null;
    if (dirty) await saveEdits();
    const result = await api.exportTranscript(transcript.id, format, path, options);
    const skipped = result.omitted_segments ? ` Passages left out for having no timestamps: ${result.omitted_segments}.` : '';
    return { text: `Exported to ${result.path}.${skipped}`, error: false, path: result.path };
  });
  const onDelete = () => perform(async () => { await api.deleteTranscript(transcript.id); onDeleted(); return null; });

  function seek(ms: number) {
    if (!player.current) return;
    player.current.currentTime = ms / 1000;
    void player.current.play().catch(() => undefined);
  }

  return (
    <article className="transcript">
      {recording.media_available && <Player api={api} id={recording.id} player={player} startAt={startAt} onTime={setTime} />}
      <p className="transcript-facts">
        {[
          transcript.language?.split(',').map(languageName).join(', '),
          transcript.model,
          formatDate(transcript.created_at),
          transcript.revision > 1 && `Version ${transcript.revision}`,
        ].filter(Boolean).join(' · ')}
      </p>
      {!timed && <p className="transcript-facts">The provider returned no timestamps or speakers, so this text does not follow the audio and cannot be exported as subtitles.</p>}

      <div className="editor-bar">
        <button className={`button ${dirty ? 'primary' : ''}`} disabled={!dirty || busy} onClick={onSave}>{dirty ? 'Save changes' : 'No changes'}</button>
        {dirty && <button className="link" disabled={busy} onClick={() => setEdits({})}>Discard changes</button>}
        {!dirty && revisions.length > 0 && (
          <label>Earlier versions
            <select value={restoreTo} onChange={(event) => setRestoreTo(event.target.value)}>
              <option value="">Choose…</option>
              {revisions.map(({ revision }) => <option key={revision} value={revision}>{revision === 1 ? 'Original from provider' : `Version ${revision}`}</option>)}
            </select>
          </label>
        )}
        {!dirty && restoreTo && <button className="button" disabled={busy} onClick={onRestore}>Restore</button>}
      </div>

      {segments.length > 0 ? (
        <ol className="segments">
          {segments.map((segment, index) => {
            const label = speakerOf(segment);
            const changed = label !== null && (index === 0 || label !== speakerOf(segments[index - 1]));
            return (
              <li key={segment.id} className={segment.id === playing ? 'playing' : ''}>
                {segment.start_ms === null ? <span className="stamp" /> : (
                  <button className="stamp" disabled={!recording.media_available} aria-label={`Play from ${formatDuration(segment.start_ms)}`} onClick={() => seek(segment.start_ms!)}>
                    {formatDuration(segment.start_ms)}
                  </button>
                )}
                <div>
                  {changed && <strong>{label}</strong>}
                  <TextBox label={`Text at ${formatDuration(segment.start_ms)}`} value={edits[segment.id] ?? segment.text} onChange={(text) => change(segment.id, text, segment.text)} />
                </div>
              </li>
            );
          })}
        </ol>
      ) : <TextBox label="Transcript text" value={edits[''] ?? transcript.text} onChange={(text) => change('', text, transcript.text)} />}

      <div className="editor-bar export">
        <label>Export as
          <select value={format} onChange={(event) => setFormat(event.target.value as ExportFormat)}>
            {(Object.keys(FORMATS) as ExportFormat[]).map((key) => <option key={key} value={key} disabled={!timed && isSubtitle(key)}>{FORMATS[key]}</option>)}
          </select>
        </label>
        {timed && !isSubtitle(format) && (
          <label><input type="checkbox" checked={options.timestamps} onChange={(event) => setOptions({ ...options, timestamps: event.target.checked })} />Timestamps</label>
        )}
        {labelled && <label><input type="checkbox" checked={options.speakers} onChange={(event) => setOptions({ ...options, speakers: event.target.checked })} />Speakers</label>}
        <button className="button" disabled={busy} onClick={onExport}>{dirty ? 'Save and export' : 'Export'}</button>
        <button className="link" disabled={busy} onClick={() => setDeleting(true)}>Delete transcript</button>
      </div>
      {message && !deleting && (
        <p className={message.error ? 'error-text' : ''} role={message.error ? 'alert' : 'status'}>
          {message.text} {message.path && <button className="link" onClick={() => void revealItemInDir(message.path!).catch(() => undefined)}>Show in folder</button>}
        </p>
      )}
      {deleting && (
        <ConfirmDialog
          title="Delete this transcript?"
          confirmLabel="Delete transcript"
          busyLabel="Deleting…"
          tone="danger"
          busy={busy}
          error={message?.error ? message.text : ''}
          onConfirm={onDelete}
          onCancel={() => { setDeleting(false); setMessage(null); }}
        >
          The text, your corrections and its earlier versions will be removed. The recording stays. Deleting it here does not delete anything already sent to a provider.
        </ConfirmDialog>
      )}
    </article>
  );
}

/** Grows with its text, so a transcript reads as one page. */
function TextBox({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return <div className="text-box" data-value={value}><textarea aria-label={label} rows={1} value={value} onChange={(event) => onChange(event.target.value)} /></div>;
}

type PlayerProps = { api: Api; id: string; player: RefObject<HTMLAudioElement | null>; startAt: number | null; onTime: (ms: number) => void };

export function Player({ api, id, player, startAt, onTime }: PlayerProps) {
  const [source, setSource] = useState<string>();
  const [attempt, setAttempt] = useState<'original' | 'converted' | 'failed'>('original');

  useEffect(() => {
    if (attempt === 'failed') return;
    let active = true;
    api.playbackUrl(id, attempt === 'converted')
      .then((url) => { if (active) setSource(url); })
      .catch(() => { if (active) setAttempt('failed'); });
    return () => { active = false; };
  }, [api, id, attempt]);
  // Let go of the file at once, so that it can be deleted.
  useEffect(() => {
    const element = player.current;
    return () => { element?.removeAttribute('src'); element?.load(); };
  }, [player]);

  if (attempt === 'failed') return <p className="notice error" role="alert">This recording could not be played. You can still read and transcribe it.</p>;
  return (
    <audio
      ref={player}
      controls
      preload="metadata"
      src={source}
      aria-label="Recording"
      onLoadedMetadata={(event) => { if (startAt !== null) event.currentTarget.currentTime = startAt / 1000; }}
      onTimeUpdate={(event) => onTime(event.currentTarget.currentTime * 1000)}
      onError={() => { if (source) { setSource(undefined); setAttempt(attempt === 'original' ? 'converted' : 'failed'); } }}
    />
  );
}
