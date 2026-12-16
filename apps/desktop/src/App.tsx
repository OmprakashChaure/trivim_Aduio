import { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { getCurrentWebview } from '@tauri-apps/api/webview';
import { open } from '@tauri-apps/plugin-dialog';
import { AudioLines, FileAudio, House, Plus, Settings2, Waves, X } from 'lucide-react';
import { connect, ServiceUnavailable, type Api, type Settings } from './api';
import { ConfirmDialog } from './components';
import { errorText, formatDuration } from './format';
import { useCapture } from './useCapture';
import mark from './assets/trivim-mark.png';
import wordmark from './assets/trivim-wordmark-light.png';
import { ImportView, type ImportItem } from './views/ImportView';
import { Library } from './views/Library';
import { CaptureRunning, CaptureSetup } from './views/LiveCapture';
import { Overview } from './views/Overview';
import { Providers } from './views/Providers';
import { RecordingView } from './views/RecordingView';
import { SettingsView } from './views/SettingsView';

type View = 'overview' | 'import' | 'library' | 'live' | 'providers' | 'settings';
const NAVIGATION = [
  { id: 'overview', label: 'Overview', icon: House },
  { id: 'import', label: 'Add recordings', icon: Plus },
  { id: 'library', label: 'Library', icon: FileAudio },
  { id: 'live', label: 'Live capture', icon: AudioLines },
  { id: 'providers', label: 'Providers', icon: Waves },
  { id: 'settings', label: 'Settings', icon: Settings2 },
] as const;
const EXTENSIONS = ['mp3', 'wav', 'm4a', 'flac', 'aac', 'ogg', 'mp4', 'mov', 'webm'];

export default function App() {
  const [view, setView] = useState<View>('overview');
  const [opened, setOpened] = useState<{ id: string; at: number | null } | null>(null);
  const [api, setApi] = useState<Api | null>(null);
  const [connection, setConnection] = useState<'starting' | 'ready' | 'failed'>('starting');
  const [settings, setSettings] = useState<Settings>({ close_to_tray: true, microphone: null, output_device: null });
  const [notice, setNotice] = useState<{ text: string; error: boolean } | null>(null);
  const [imports, setImports] = useState<ImportItem[]>([]);
  const [dragging, setDragging] = useState(false);
  const [revision, setRevision] = useState(0);
  const [focusSearch, setFocusSearch] = useState(0);
  const [leaving, setLeaving] = useState<(() => void) | null>(null);
  const [quitting, setQuitting] = useState<{ busy: boolean; error: string } | null>(null);
  const unsaved = useRef(false);
  const nextKey = useRef(0);
  const queue = useRef(Promise.resolve());

  const start = useCallback(async () => {
    setConnection('starting');
    try {
      const client = await connect();
      const saved = await client.settings();
      await invoke('set_close_to_tray', { enabled: saved.close_to_tray });
      setSettings(saved);
      setApi(client);
      setNotice(null);
      setConnection('ready');
    } catch {
      setConnection('failed');
    }
  }, []);
  useEffect(() => { void start(); }, [start]);

  const report = useCallback((error: unknown) => {
    if (error instanceof ServiceUnavailable) setConnection('failed');
    else setNotice({ text: errorText(error), error: true });
  }, []);

  const markUnsaved = useCallback((dirty: boolean) => {
    unsaved.current = dirty;
    void invoke('set_unsaved_edits', { unsaved: dirty });
  }, []);
  /** Changes page, asking first if that would lose corrections. */
  const move = useCallback((next: View, recording: { id: string; at: number | null } | null) => {
    const change = () => { setView(next); setOpened(recording); setNotice(null); setLeaving(null); };
    if (unsaved.current) setLeaving(() => change);
    else change();
  }, []);
  const go = useCallback((next: View) => move(next, null), [move]);
  const openRecording = useCallback((id: string, at: number | null = null) => move('library', { id, at }), [move]);

  const recorder = useCapture(api, (id, reason) => {
    setRevision((value) => value + 1);
    if (reason) setNotice({ text: reason, error: true });
    if (view === 'live' && !opened && !quitting) { setView('library'); setOpened({ id, at: null }); }
  });
  const { live, stop } = recorder;
  const stopRecording = useCallback(() => { void stop().catch(report); }, [stop, report]);

  useEffect(() => {
    const listeners = [listen('stop-requested', stopRecording), listen('quit-requested', () => setQuitting({ busy: false, error: '' }))];
    return () => { for (const listener of listeners) void listener.then((end) => end()); };
  }, [stopRecording]);

  async function quit() {
    setQuitting({ busy: true, error: '' });
    try {
      await stop();
      await invoke('quit');
    } catch (error) {
      setQuitting({ busy: false, error: errorText(error) });
    }
  }

  const importFiles = useCallback((paths: string[]) => {
    if (!api || paths.length === 0) return;
    const added = paths.map((path): ImportItem => ({ key: nextKey.current++, path, state: 'waiting' }));
    const update = (key: number, change: Partial<ImportItem>) =>
      setImports((items) => items.map((item) => (item.key === key ? { ...item, ...change } : item)));
    setImports((items) => [...added, ...items]);
    go('import');
    for (const { key, path } of added) {
      queue.current = queue.current.then(async () => {
        update(key, { state: 'working' });
        try {
          const { recording_id } = await api.importFile(path);
          update(key, { state: 'done', recordingId: recording_id });
          setRevision((value) => value + 1);
        } catch (error) {
          update(key, { state: 'failed', message: errorText(error) });
          if (error instanceof ServiceUnavailable) report(error);
        }
      });
    }
  }, [api, go, report]);

  const chooseFiles = useCallback(async () => {
    const selected = await open({ multiple: true, title: 'Choose audio or video', filters: [{ name: 'Audio and video', extensions: EXTENSIONS }] });
    if (selected) importFiles(selected);
  }, [importFiles]);

  useEffect(() => {
    const unlisten = getCurrentWebview().onDragDropEvent(({ payload }) => {
      setDragging(payload.type === 'enter' || payload.type === 'over');
      if (payload.type === 'enter') go('import');
      if (payload.type === 'drop') importFiles(payload.paths);
    });
    return () => { void unlisten.then((stop) => stop()); };
  }, [go, importFiles]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!event.ctrlKey || event.altKey || event.shiftKey || document.querySelector('dialog[open]')) return;
      if (event.key === 'o') { event.preventDefault(); void chooseFiles(); }
      if (event.key === 'f') { event.preventDefault(); go('library'); setFocusSearch((value) => value + 1); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [chooseFiles, go]);

  async function changeSettings(next: Settings) {
    if (!api) return;
    setSettings(next);
    try {
      await api.saveSettings(next);
      await invoke('set_close_to_tray', { enabled: next.close_to_tray });
    } catch (error) {
      setSettings(settings);
      report(error);
    }
  }

  function recordingDeleted(title: string) {
    setImports((items) => items.filter((item) => item.recordingId !== opened?.id));
    setRevision((value) => value + 1);
    go('library');
    setNotice({ text: `“${title}” was deleted.`, error: false });
  }

  function renderView(client: Api) {
    if (opened) {
      return <RecordingView key={opened.id} api={client} id={opened.id} startAt={opened.at} onUnsaved={markUnsaved} onError={report} onBack={() => go('library')} onDeleted={recordingDeleted} onProviders={() => go('providers')} />;
    }
    switch (view) {
      case 'overview':
        return <Overview api={client} revision={revision} onError={report} onChoose={chooseFiles} onOpen={openRecording} onNavigate={go} />;
      case 'import':
        return <ImportView items={imports} dragging={dragging} onChoose={chooseFiles} onOpen={openRecording} />;
      case 'library':
        return <Library api={client} revision={revision} focusSearch={focusSearch} onError={report} onAdd={() => go('import')} onOpen={openRecording} />;
      case 'live':
        return live
          ? <CaptureRunning live={live} stopping={recorder.stopping} onPause={(paused) => void recorder.pause(paused).catch(report)} onStop={stopRecording} />
          : <CaptureSetup api={client} settings={settings} onStart={recorder.start} onError={report} onProviders={() => go('providers')} />;
      case 'providers':
        return <Providers api={client} onError={report} />;
      case 'settings':
        return <SettingsView api={client} settings={settings} onChange={changeSettings} onError={report} />;
    }
  }

  return (
    <div className="shell">
      <aside>
        <div className="brand"><img src={mark} alt="" /><img className="wordmark" src={wordmark} alt="Trivim" /></div>
        <nav aria-label="Main">
          {NAVIGATION.map(({ id, label, icon: Icon }) => (
            <button key={id} aria-current={view === id ? 'page' : undefined} onClick={() => go(id)}><Icon size={19} />{label}</button>
          ))}
        </nav>
        {live && (
          <button className={`recording-now ${live.capture.paused ? 'paused' : ''}`} onClick={() => go('live')} aria-label="Open the running recording">
            <i className="dot" /><span>{live.capture.paused ? 'Paused' : 'Recording'}</span><span>{formatDuration(live.capture.elapsed_ms)}</span>
          </button>
        )}
        <p className="tagline">Technology <i /> Touch <i /> Transformation</p>
      </aside>
      <main>
        {notice && (
          <div className={`notice ${notice.error ? 'error' : ''}`} role={notice.error ? 'alert' : 'status'}>
            <span>{notice.text}</span>
            <button aria-label="Dismiss" onClick={() => setNotice(null)}><X size={17} /></button>
          </div>
        )}
        {connection === 'ready' && api && renderView(api)}
        {connection === 'starting' && <p className="empty" role="status">Starting Trivim…</p>}
        {connection === 'failed' && (
          <div className="failure" role="alert">
            <h1>Trivim’s local service isn’t running</h1>
            <p>Your recordings are still on this computer. Restart the service to keep working.</p>
            <button className="button primary" onClick={start}>Restart service</button>
          </div>
        )}
      </main>
      {leaving && (
        <ConfirmDialog title="Leave without saving?" confirmLabel="Discard changes" busyLabel="" tone="danger" busy={false} error="" onConfirm={leaving} onCancel={() => setLeaving(null)}>
          Your corrections to this transcript have not been saved.
        </ConfirmDialog>
      )}
      {quitting && (
        <ConfirmDialog
          title={live ? 'Stop recording and quit?' : 'Quit without saving?'}
          confirmLabel={live ? 'Stop and quit' : 'Quit'}
          busyLabel={live ? 'Saving…' : 'Closing…'}
          tone="danger"
          busy={quitting.busy}
          error={quitting.error}
          onConfirm={quit}
          onCancel={() => setQuitting(null)}
        >
          {live && 'Trivim is still recording. The recording will be stopped and saved before Trivim closes. '}
          {unsaved.current && 'Your corrections to the open transcript have not been saved and will be lost.'}
        </ConfirmDialog>
      )}
    </div>
  );
}
