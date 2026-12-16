import { useCallback, useEffect, useState } from 'react';
import { ArrowLeft, Trash2 } from 'lucide-react';
import type { Api, RecordingDetail } from '../api';
import { ConfirmDialog, PageHeader } from '../components';
import { errorText, formatBytes, formatDate, formatDuration, formatStatus, SOURCE_LABELS } from '../format';
import { TranscriptPanel } from './TranscriptPanel';

type Props = { api: Api; id: string; startAt: number | null; onUnsaved: (dirty: boolean) => void; onError: (error: unknown) => void; onBack: () => void; onDeleted: (title: string) => void; onProviders: () => void };

const GAPS: Record<string, string> = { paused: 'pause', computer_asleep: 'computer asleep', microphone_silent: 'microphone sent nothing', audio_dropped: 'audio lost' };

export function RecordingView({ api, id, startAt, onUnsaved, onError, onBack, onDeleted, onProviders }: Props) {
  const [recording, setRecording] = useState<RecordingDetail | null>(null);
  const [confirming, setConfirming] = useState<'audio' | 'everything' | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');

  const refresh = useCallback(async () => {
    try {
      setRecording(await api.recording(id));
    } catch (error) {
      onError(error);
    }
  }, [api, id, onError]);
  useEffect(() => { void refresh(); }, [refresh]);

  async function remove() {
    setDeleting(true);
    setDeleteError('');
    try {
      if (confirming === 'audio') {
        await api.deleteAudio(id);
        await refresh();
        setConfirming(null);
      } else {
        await api.deleteRecording(id);
        onUnsaved(false);
        onDeleted(recording?.title ?? '');
      }
    } catch (error) {
      setDeleteError(errorText(error));
    } finally {
      setDeleting(false);
    }
  }

  const { audio_codec, sample_rate, channels, devices, gaps = [], warnings = [], stopped_early } = recording?.metadata ?? {};
  const tracks = recording?.tracks.filter((track) => track.source_type !== 'mixed') ?? [];
  const audio = tracks.length > 0 ? `${tracks.length > 1 ? `${tracks.length} tracks, ` : ''}${tracks[0].codec}, ${tracks[0].sample_rate / 1000} kHz` : [audio_codec, sample_rate && `${sample_rate / 1000} kHz`, channels && `${channels} ch`].filter(Boolean).join(', ');

  return (
    <>
      <button className="link back" onClick={onBack}><ArrowLeft size={16} />Library</button>
      {recording && (
        <>
          <PageHeader title={recording.title} action={(
            <div className="header-actions">
              {recording.transcript && recording.media_available && <button className="link" onClick={() => setConfirming('audio')}>Delete audio only</button>}
              <button className="button" onClick={() => setConfirming('everything')}><Trash2 size={16} />Delete</button>
            </div>
          )}>
            {recording.original_filename ?? Object.values(devices ?? {}).join(' and ')}
          </PageHeader>
          {!recording.media_available && recording.media_path && <p className="notice error" role="alert">The media file for this recording is missing from your library folder.</p>}
          {!recording.media_available && !recording.media_path && recording.status !== 'recording' && <p className="notice">There is no audio for this recording{recording.transcript ? '. You deleted it and kept the transcript' : ''}.</p>}
          {[...(stopped_early ? [stopped_early] : []), ...warnings].map((text) => <p key={text} className="notice">{text}</p>)}
          {gaps.length > 0 && <p className="note gaps">Not in the audio: {gaps.map((gap) => `${GAPS[gap.kind] ?? 'gap'} at ${formatDuration(gap.at_ms)} (${formatDuration(gap.length_ms)})`).join(', ')}</p>}
          <dl className="facts">
            <div><dt>Status</dt><dd>{formatStatus(recording.status)}</dd></div>
            <div><dt>Source</dt><dd>{SOURCE_LABELS[recording.source_type]}</dd></div>
            <div><dt>Length</dt><dd>{formatDuration(recording.duration_ms)}</dd></div>
            <div><dt>Size</dt><dd>{recording.size_bytes === null ? '–' : formatBytes(recording.size_bytes)}</dd></div>
            <div><dt>Audio</dt><dd>{audio || '–'}</dd></div>
            <div><dt>Added</dt><dd>{formatDate(recording.created_at)}</dd></div>
          </dl>
          <TranscriptPanel api={api} recording={recording} startAt={startAt} onUnsaved={onUnsaved} onRefresh={refresh} onError={onError} onProviders={onProviders} />
          {confirming && (
            <ConfirmDialog
              title={confirming === 'audio' ? 'Delete the audio only?' : 'Delete this recording?'}
              confirmLabel={confirming === 'audio' ? 'Delete audio' : 'Delete recording'}
              busyLabel="Deleting…"
              tone="danger"
              busy={deleting}
              error={deleteError}
              onConfirm={remove}
              onCancel={() => { setConfirming(null); setDeleteError(''); }}
            >
              {confirming === 'audio'
                ? 'The audio will be removed from your Trivim library and the transcript stays. You will not be able to play or transcribe this recording again.'
                : `“${recording.title}”, its transcripts and its audio in your Trivim library will be removed.`}
              {recording.source_type === 'file' && ' The original file you added is not affected.'} Deleting it here does not delete anything already sent to a provider.
            </ConfirmDialog>
          )}
        </>
      )}
    </>
  );
}
