import { useEffect, useRef, useState } from 'react';
import { AudioLines, Blend, Mic, Pause, Play, Square } from 'lucide-react';
import type { Api, CaptureMode, CaptureRequest, CaptureSource, Device, MicrophoneTest, Provider, Settings } from '../api';
import { ConfirmDialog, PageHeader } from '../components';
import { errorText, formatDuration, languageChoices, languageName, SOURCE_LABELS } from '../format';
import type { LiveState } from '../useCapture';

const MODES = [
  { id: 'microphone', icon: Mic, title: 'Microphone', text: 'Your voice, from the input device you pick.' },
  { id: 'system', icon: AudioLines, title: 'System audio', text: 'Everything playing through a Windows output device, including notifications.' },
  { id: 'combined', icon: Blend, title: 'Both together', text: 'Microphone and system audio, kept as separate tracks.' },
] as const;
const sourcesOf = (mode: CaptureMode): CaptureSource[] => (mode === 'combined' ? ['microphone', 'system'] : [mode]);

type SetupProps = {
  api: Api;
  settings: Settings;
  onStart: (options: CaptureRequest) => Promise<void>;
  onError: (error: unknown) => void;
  onProviders: () => void;
};

export function CaptureSetup({ api, settings, onStart, onError, onProviders }: SetupProps) {
  const [devices, setDevices] = useState<Device[] | null>(null);
  const [looks, setLooks] = useState(0);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [mode, setMode] = useState<CaptureMode>('microphone');
  const [chosen, setChosen] = useState<Record<CaptureSource, string>>({ microphone: settings.microphone ?? '', system: settings.output_device ?? '' });
  const [providerKey, setProviderKey] = useState('');
  const [language, setLanguage] = useState('');
  const [diarize, setDiarize] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');

  useEffect(() => {
    let active = true;
    const loadDevices = async () => {
      try {
        const found = await api.devices();
        if (active) setDevices(found);
        return found;
      } catch (error) {
        if (active) onError(error);
        return [];
      }
    };
    const refresh = () => { void loadDevices(); };
    void loadDevices().then((found) => {
      // With no microphone connected, start on the mode that can work.
      if (active && found.length > 0 && !found.some((device) => device.source === 'microphone')) setMode('system');
    });
    api.providers()
      .then((all) => {
        if (!active) return;
        setProviders(all);
        setProviderKey(all.find((provider) => provider.configured && provider.capabilities.streaming_transcription)?.key ?? '');
      })
      .catch((error) => { if (active) onError(error); });
    navigator.mediaDevices?.addEventListener('devicechange', refresh);
    // People often leave for Windows settings to fix a device and come back.
    window.addEventListener('focus', refresh);
    return () => {
      active = false;
      navigator.mediaDevices?.removeEventListener('devicechange', refresh);
      window.removeEventListener('focus', refresh);
    };
  }, [api, onError]);

  useEffect(() => {
    if (looks === 0) return;
    let active = true;
    api.devices().then((found) => { if (active) setDevices(found); }).catch((error) => { if (active) onError(error); });
    return () => { active = false; };
  }, [api, onError, looks]);

  const sources = sourcesOf(mode);
  const available = (source: CaptureSource) => devices?.filter((device) => device.source === source) ?? [];
  // A device that is no longer connected falls back to the Windows default.
  const selected = (source: CaptureSource) => (available(source).some((device) => device.id === chosen[source]) ? chosen[source] : '');
  const missing = devices ? sources.filter((source) => available(source).length === 0) : [];
  const provider = providers.find((candidate) => candidate.key === providerKey);
  const labelling = diarize && provider?.capabilities.live_diarization === true;

  async function begin() {
    setBusy(true);
    setFailure('');
    try {
      await onStart({
        mode,
        microphone: selected('microphone') || null,
        output_device: selected('system') || null,
        provider: provider?.key ?? null,
        language: (provider && language) || null,
        diarize: labelling,
        upload_confirmed: provider !== undefined,
      });
    } catch (error) {
      setFailure(errorText(error));
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Live capture">Record a conversation and read it as it happens.</PageHeader>
      <fieldset className="modes" aria-label="What to record">
        {MODES.map(({ id, icon: Icon, title, text }) => (
          <label key={id}>
            <input type="radio" name="mode" aria-label={title} checked={mode === id} onChange={() => setMode(id)} />
            <Icon size={26} /><strong>{title}</strong><span>{text}</span>
          </label>
        ))}
      </fieldset>

      {missing.map((source) => (
        <p key={source} className="notice error" role="alert">
          {source === 'microphone'
            ? 'Windows reports no microphone. Connect one, or turn it on in Windows sound settings, and it will appear here.'
            : 'Windows reports no sound output device, so there is nothing to record.'}
          <button className="link" onClick={() => setLooks((count) => count + 1)}>Look again</button>
        </p>
      ))}

      <div className="capture-form">
        {sources.filter((source) => available(source).length > 0).map((source) => (
          <label key={source}>{source === 'microphone' ? 'Microphone' : 'Output device'}
            <DeviceSelect devices={available(source)} value={selected(source)} onChange={(id) => setChosen({ ...chosen, [source]: id })} />
          </label>
        ))}
        <label>Live text
          <select value={providerKey} onChange={(event) => { setProviderKey(event.target.value); setLanguage(''); }}>
            <option value="">Off, record only</option>
            {providers.map(({ key, name, configured, capabilities }) => (
              <option key={key} value={key} disabled={!configured || !capabilities.streaming_transcription}>
                {name}{!capabilities.streaming_transcription ? ' (files only)' : !configured ? ' (no key saved)' : ''}
              </option>
            ))}
          </select>
        </label>
        {provider && (
          <label>Language
            <select value={language} onChange={(event) => setLanguage(event.target.value)}>
              <option value="">Detect automatically</option>
              {languageChoices(provider.capabilities.live_languages).map((code) => <option key={code} value={code}>{languageName(code)}</option>)}
            </select>
          </label>
        )}
        {provider?.capabilities.live_diarization && (
          <label className="check"><input type="checkbox" checked={diarize} onChange={(event) => setDiarize(event.target.checked)} />Label speakers</label>
        )}
      </div>

      {sources.includes('microphone') && available('microphone').length > 0 && (
        <MicrophoneCheck key={selected('microphone')} api={api} microphone={selected('microphone') || null} disabled={busy} />
      )}
      {sources.includes('system') && <p className="note">System audio includes every sound sent to this output device, such as calls, music and notifications.</p>}
      {!provider && <p className="note">Nothing is sent anywhere. You can transcribe the recording later. <button className="link" onClick={onProviders}>Set up live text</button></p>}
      {failure && !confirming && <p className="notice error" role="alert">{failure}</p>}
      <div className="capture-actions">
        <button className="button primary" disabled={busy || !devices || missing.length > 0} onClick={() => { if (provider) setConfirming(true); else void begin(); }}>
          {busy && !confirming ? 'Starting…' : 'Start recording'}
        </button>
        <span>Make sure everyone you record has agreed to it. One recording can last up to 4 hours.</span>
      </div>

      {confirming && provider && (
        <ConfirmDialog
          title={`Send live audio to ${provider.name}?`}
          confirmLabel="Send and record"
          busyLabel="Starting…"
          tone="primary"
          busy={busy}
          error={failure}
          onConfirm={begin}
          onCancel={() => { setConfirming(false); setFailure(''); }}
        >
          This recording will be sent to {provider.name} for transcription while you record. By continuing, you authorize uploading this audio to the selected provider.
          {mode === 'combined' && ` Microphone and system audio are sent as two streams so each keeps its own text, and ${provider.name} charges for both.`}
          {labelling && ` ${provider.name} charges extra for labelling speakers.`}
        </ConfirmDialog>
      )}
    </>
  );
}

/** Shows that a microphone is heard before anything is recorded. */
function MicrophoneCheck({ api, microphone, disabled }: { api: Api; microphone: string | null; disabled: boolean }) {
  const [test, setTest] = useState<MicrophoneTest | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const running = test?.running === true;
  const open = useRef(false);

  // Leaving the page or choosing another microphone ends the test.
  useEffect(() => () => { if (open.current) void api.stopMicrophoneTest().catch(() => undefined); }, [api]);

  useEffect(() => {
    if (!running) return;
    let active = true;
    const timer = setInterval(() => {
      api.microphoneTest()
        .then((next) => { if (active) setTest(next); })
        .catch((error) => { if (active) { setTest(null); setFailure(errorText(error)); } });
    }, 100);
    return () => { active = false; clearInterval(timer); };
  }, [api, running]);

  async function perform(start: boolean) {
    setBusy(true);
    setFailure('');
    open.current = start;
    try {
      setTest(await (start ? api.startMicrophoneTest(microphone) : api.stopMicrophoneTest()));
    } catch (error) {
      open.current = false;
      setTest(null);
      setFailure(errorText(error));
    }
    setBusy(false);
  }

  const problem = failure || (!running && test?.problem) || '';
  let message = 'Check that your microphone is heard. Nothing is saved or sent.';
  if (problem) message = problem;
  else if (running) message = test.heard ? `Trivim hears ${test.device}.` : `Listening to ${test.device}. Say something.`;
  else if (test) message = `${test.device} works. ${formatDuration(test.captured_ms)} of audio arrived, with sound in it. Nothing was saved.`;
  return (
    <div className="microphone-check">
      <button className="button" disabled={disabled || busy} onClick={() => void perform(!running)}>{running ? 'Stop test' : 'Test microphone'}</button>
      <meter min={0} max={1} value={running ? Math.sqrt(test.level) : 0} aria-label="Microphone test level" />
      <p className={problem ? 'error-text' : ''} role={problem ? 'alert' : 'status'}>{message}</p>
    </div>
  );
}

export function DeviceSelect({ devices, value, onChange }: { devices: Device[]; value: string; onChange: (id: string) => void }) {
  const standard = devices.find((device) => device.is_default);
  return (
    <select value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">Windows default{standard && ` (${standard.id})`}</option>
      {devices.map((device) => <option key={device.id} value={device.id}>{device.id}</option>)}
    </select>
  );
}

type RunningProps = { live: LiveState; stopping: boolean; onPause: (paused: boolean) => void; onStop: () => void };

export function CaptureRunning({ live, stopping, onPause, onStop }: RunningProps) {
  const { capture, segments, partials, levels, warnings, microphoneProblem } = live;
  const sources = sourcesOf(capture.mode);
  const hearing = sources.filter((source) => partials[source]);
  const from = (source: CaptureSource | null) => (sources.length > 1 && source ? ` · ${SOURCE_LABELS[source]}` : '');
  return (
    <>
      <PageHeader title={capture.title}>
        {capture.provider ? `Audio is being sent to ${capture.provider} for live text.` : 'Recording only. Nothing is being sent anywhere.'}
      </PageHeader>
      <div className={`recorder ${capture.paused ? 'paused' : ''}`}>
        <div className="recorder-state" role="status"><i className="dot" />{stopping ? 'Saving' : capture.paused ? 'Paused' : 'Recording'}</div>
        <div className="timer">{formatDuration(capture.elapsed_ms)}</div>
        <div className="recorder-actions">
          <button className="button" disabled={stopping} onClick={() => onPause(!capture.paused)}>
            {capture.paused ? <><Play size={16} />Resume</> : <><Pause size={16} />Pause</>}
          </button>
          <button className="button danger" disabled={stopping} onClick={onStop}><Square size={14} />{stopping ? 'Saving…' : 'Stop'}</button>
        </div>
        {sources.map((source) => (
          <div key={source} className="level">
            <span>{SOURCE_LABELS[source]}<small>{capture.devices[source]}</small></span>
            <meter min={0} max={1} value={Math.sqrt(levels[source] ?? 0)} aria-label={`${SOURCE_LABELS[source]} level`} />
          </div>
        ))}
      </div>
      {microphoneProblem && !stopping && <p className="notice error" role="alert">{microphoneProblem}</p>}
      {warnings.map((message) => <p key={message} className="notice error" role="alert">{message}</p>)}
      {capture.provider && (
        <section className="live-text" aria-label="Live text">
          {segments.map((segment) => (
            <p key={segment.id}><span className="stamp">{formatDuration(segment.start_ms)}{segment.speaker ? ` · ${segment.speaker}` : from(segment.source)}</span>{segment.text}</p>
          ))}
          {hearing.map((source) => (
            <p key={source} className="interim"><span className="stamp">Hearing{from(source)}</span>{partials[source]}</p>
          ))}
          {segments.length === 0 && hearing.length === 0 && <p className="empty">Text appears here as people speak.</p>}
        </section>
      )}
    </>
  );
}

