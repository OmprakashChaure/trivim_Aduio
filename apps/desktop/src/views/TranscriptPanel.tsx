import { useEffect, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import type { Api, Job, Provider, RecordingDetail, Transcript } from '../api';
import { ConfirmDialog } from '../components';
import { errorText, formatDate, languageChoices, languageName } from '../format';
import { Player, TranscriptEditor } from './TranscriptEditor';

const isActive = (job: Job | null) => job !== null && ['queued', 'preparing', 'transcribing'].includes(job.status);

type Props = {
  api: Api;
  recording: RecordingDetail;
  startAt: number | null;
  onUnsaved: (dirty: boolean) => void;
  onRefresh: () => Promise<void>;
  onError: (error: unknown) => void;
  onProviders: () => void;
};

export function TranscriptPanel({ api, recording, startAt, onUnsaved, onRefresh, onError, onProviders }: Props) {
  const [providers, setProviders] = useState<Provider[] | null>(null);
  const [providerKey, setProviderKey] = useState('');
  const [language, setLanguage] = useState('');
  const [diarize, setDiarize] = useState(false);
  const [older, setOlder] = useState<Transcript | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [startError, setStartError] = useState('');

  const { job, transcripts } = recording;
  const transcript = older ?? recording.transcript;
  const active = isActive(job);

  useEffect(() => {
    let current = true;
    api.providers()
      .then((all) => {
        if (!current) return;
        const ready = all.filter((provider) => provider.configured);
        setProviders(ready);
        setProviderKey(ready[0]?.key ?? '');
      })
      .catch((error) => { if (current) onError(error); });
    return () => { current = false; };
  }, [api, onError]);

  // Each refresh replaces `recording`, which schedules the next one until the job ends.
  useEffect(() => {
    if (!active) return;
    const timer = setTimeout(() => { void onRefresh(); }, 1000);
    return () => clearTimeout(timer);
  }, [active, recording, onRefresh]);

  async function start() {
    setBusy(true);
    setStartError('');
    try {
      await api.transcribe(recording.id, providerKey, language || null, diarize && provider?.capabilities.diarization === true);
      setOlder(null);
      await onRefresh();
      setConfirming(false);
    } catch (error) {
      setStartError(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (!job) return;
    setBusy(true);
    try {
      await api.cancelJob(job.id);
      await onRefresh();
    } catch (error) {
      onError(error);
    } finally {
      setBusy(false);
    }
  }

  async function showVersion(id: string) {
    try {
      setOlder(id === recording.transcript?.id ? null : await api.transcript(id));
    } catch (error) {
      onError(error);
    }
  }

  const provider = providers?.find((candidate) => candidate.key === providerKey);
  const providerName = provider?.name ?? '';
  const isLive = job?.mode === 'stream';

  return (
    <section>
      <h2>Transcript</h2>

      {active && isLive && <p className="notice">This recording is still running. Open Live capture to follow or stop it.</p>}
      {active && job && !isLive && (
        <div className="progress" role="status">
          <LoaderCircle className="spin" size={20} />
          <span>{progressText(job)}</span>
          <button className="button" onClick={cancel} disabled={busy}>Cancel</button>
        </div>
      )}

      {!active && job?.status === 'failed' && (
        <p className="notice error" role="alert">{job.error_message_safe ?? 'The transcription failed.'}</p>
      )}
      {!active && job?.status === 'cancelled' && <p className="notice">The transcription was cancelled.</p>}

      {!active && providers?.length === 0 && (
        <div className="transcribe-empty">
          <p>Connect a provider to turn this recording into text.</p>
          <button className="button primary" onClick={onProviders}>Set up a provider</button>
        </div>
      )}
      {!active && providers !== null && providers.length > 0 && recording.media_available && (
        <div className="filters transcribe">
          <label>Provider
            <select value={providerKey} onChange={(event) => { setProviderKey(event.target.value); setLanguage(''); }}>
              {providers.map((provider) => <option key={provider.key} value={provider.key}>{provider.name}</option>)}
            </select>
          </label>
          <label>Language
            <select value={language} onChange={(event) => setLanguage(event.target.value)}>
              <option value="">Detect automatically</option>
              {languageChoices(provider?.capabilities.supported_languages ?? []).map((code) => <option key={code} value={code}>{languageName(code)}</option>)}
            </select>
          </label>
          {provider?.capabilities.diarization && <label><input type="checkbox" checked={diarize} onChange={(event) => setDiarize(event.target.checked)} />Label speakers</label>}
          <button className={`button ${transcript ? '' : 'primary'}`} onClick={() => setConfirming(true)}>
            {transcript ? 'Transcribe again' : 'Transcribe'}
          </button>
        </div>
      )}

      {transcript && transcripts.length > 1 && (
        <div className="filters">
          <label>Showing
            <select value={transcript.id} onChange={(event) => void showVersion(event.target.value)}>
              {transcripts.map((version) => <option key={version.id} value={version.id}>{version.model}, {formatDate(version.created_at)}</option>)}
            </select>
          </label>
        </div>
      )}
      {transcript && !(active && isLive) && (
        <TranscriptEditor
          key={transcript.id}
          api={api}
          recording={recording}
          initial={transcript}
          startAt={startAt}
          onDirty={onUnsaved}
          onDeleted={() => { setOlder(null); void onRefresh(); }}
        />
      )}
      {!transcript && !active && recording.media_available && <RecordingPlayer api={api} id={recording.id} />}

      {confirming && (
        <ConfirmDialog
          title={`Send this recording to ${providerName}?`}
          confirmLabel="Upload and transcribe"
          busyLabel="Starting…"
          tone="primary"
          busy={busy}
          error={startError}
          onConfirm={start}
          onCancel={() => { setConfirming(false); setStartError(''); }}
        >
          This recording will be sent to {providerName} for transcription. By continuing, you authorize uploading this audio to the selected provider.
        </ConfirmDialog>
      )}
    </section>
  );
}

function RecordingPlayer({ api, id }: { api: Api; id: string }) {
  const player = useRef<HTMLAudioElement>(null);
  return <Player api={api} id={id} player={player} startAt={null} onTime={() => undefined} />;
}

function progressText(job: Job): string {
  if (job.status === 'queued') return 'Waiting for another transcription to finish…';
  if (job.status === 'preparing') return 'Preparing the audio…';
  const done = job.progress_value === null ? '' : ` ${Math.round(job.progress_value * 100)}% done.`;
  return `Transcribing. This can take a few minutes.${done}`;
}
