import { useEffect, useState } from 'react';
import { disable, enable, isEnabled } from '@tauri-apps/plugin-autostart';
import type { Api, Device, Diagnostics, Settings } from '../api';
import { PageHeader } from '../components';
import { formatBytes } from '../format';
import { DeviceSelect } from './LiveCapture';

type Props = { api: Api; settings: Settings; onChange: (settings: Settings) => void; onError: (error: unknown) => void };

export function SettingsView({ api, settings, onChange, onError }: Props) {
  const [diagnostics, setDiagnostics] = useState<Diagnostics | null>(null);
  const [devices, setDevices] = useState<Device[]>([]);
  const [atSignIn, setAtSignIn] = useState(false);

  useEffect(() => {
    let active = true;
    void isEnabled().then((value) => { if (active) setAtSignIn(value); }).catch(() => undefined);
    Promise.all([api.diagnostics(), api.devices()])
      .then(([details, found]) => { if (active) { setDiagnostics(details); setDevices(found); } })
      .catch((error) => { if (active) onError(error); });
    return () => { active = false; };
  }, [api, onError]);

  async function changeSignIn(on: boolean) {
    setAtSignIn(on);
    try {
      await (on ? enable() : disable());
    } catch (error) {
      setAtSignIn(!on);
      onError(error);
    }
  }

  const microphones = devices.filter((device) => device.source === 'microphone');
  const outputs = devices.filter((device) => device.source === 'system');
  const known = (list: Device[], id: string | null) => (list.some((device) => device.id === id) ? id! : '');

  return (
    <>
      <PageHeader title="Settings" />
      <section className="settings-section">
        <h2>Starting and closing</h2>
        <label className="toggle">
          <input type="checkbox" checked={settings.close_to_tray} onChange={(event) => onChange({ ...settings, close_to_tray: event.target.checked })} />
          <span><strong>Keep Trivim running in the system tray</strong>A recording carries on while the window is closed. When this is off, closing the window quits Trivim.</span>
        </label>
        <label className="toggle">
          <input type="checkbox" checked={atSignIn} onChange={(event) => void changeSignIn(event.target.checked)} />
          <span><strong>Start Trivim when I sign in to Windows</strong>It starts in the system tray and does not record until you ask it to.</span>
        </label>
      </section>
      <section className="settings-section">
        <h2>Audio</h2>
        <div className="capture-form">
          <label>Microphone
            <DeviceSelect devices={microphones} value={known(microphones, settings.microphone)} onChange={(id) => onChange({ ...settings, microphone: id || null })} />
          </label>
          <label>Output device for system audio
            <DeviceSelect devices={outputs} value={known(outputs, settings.output_device)} onChange={(id) => onChange({ ...settings, output_device: id || null })} />
          </label>
        </div>
        <p className="note">Live recordings are saved as FLAC, which loses no quality, and are kept until you delete them.</p>
      </section>
      <section className="settings-section">
        <h2>Privacy</h2>
        <p>Recordings and transcripts stay on this computer until you delete them. Audio is sent to a provider only when you confirm a transcription or turn on live text. Trivim does not send usage data.</p>
      </section>
      <section className="settings-section">
        <h2>Diagnostics</h2>
        {diagnostics && (
          <dl className="facts wide">
            <div>
              <dt>Media checks (ffprobe)</dt>
              <dd className={diagnostics.ffprobe_version ? '' : 'error-text'}>{diagnostics.ffprobe_version ?? 'Not installed. Files cannot be added.'}</dd>
            </div>
            <div><dt>Microphones</dt><dd>{diagnostics.microphones || 'None connected'}</dd></div>
            <div><dt>Output devices</dt><dd>{diagnostics.output_devices || 'None connected'}</dd></div>
            <div><dt>Providers with a key</dt><dd>{diagnostics.configured_providers === null ? 'Windows Credential Manager could not be read' : diagnostics.configured_providers.join(', ') || 'None'}</dd></div>
            <div><dt>Library folder</dt><dd><code>{diagnostics.data_dir}</code></dd></div>
            <div><dt>Database</dt><dd><code>{diagnostics.database_path}</code></dd></div>
            <div><dt>Logs</dt><dd><code>{diagnostics.logs_dir}</code></dd></div>
            <div><dt>Free disk space</dt><dd>{formatBytes(diagnostics.free_bytes)}</dd></div>
            <div><dt>Versions</dt><dd>Service {diagnostics.version}, SQLite {diagnostics.sqlite_version}, schema {diagnostics.schema_version}</dd></div>
          </dl>
        )}
      </section>
    </>
  );
}
