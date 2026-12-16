import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { openUrl } from '@tauri-apps/plugin-opener';
import type { Api, Provider } from '../api';
import { PageHeader } from '../components';
import { errorText, languageName } from '../format';

const DOCUMENTATION: Record<string, string> = {
  openai: 'https://platform.openai.com/api-keys',
  deepgram: 'https://developers.deepgram.com/docs/create-additional-api-keys',
  google: 'https://docs.cloud.google.com/speech-to-text/docs/setup',
  assemblyai: 'https://www.assemblyai.com/docs',
  elevenlabs: 'https://elevenlabs.io/docs',
  speechmatics: 'https://docs.speechmatics.com/',
  sarvam: 'https://docs.sarvam.ai/',
};

export function Providers({ api, onError }: { api: Api; onError: (error: unknown) => void }) {
  const [providers, setProviders] = useState<Provider[]>([]);
  const load = useCallback(async () => {
    try {
      setProviders(await api.providers());
    } catch (error) {
      onError(error);
    }
  }, [api, onError]);
  useEffect(() => { void load(); }, [load]);

  return (
    <>
      <PageHeader title="Providers">
        Trivim uses your own account with a speech-to-text service. Audio is sent only when you start a transcription or live text.
      </PageHeader>
      {providers.map((provider) => <ProviderCard key={provider.key} api={api} provider={provider} onChanged={load} />)}
    </>
  );
}

function ProviderCard({ api, provider, onChanged }: { api: Api; provider: Provider; onChanged: () => Promise<void> }) {
  // Uncontrolled, so the key is never held in React state.
  const input = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const isAccount = provider.key === 'google';
  const credential = isAccount ? 'key' : 'API key';
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ text: string; error: boolean } | null>(null);

  async function perform(working: string, action: () => Promise<string>) {
    setBusy(true);
    setResult({ text: working, error: false });
    try {
      setResult({ text: await action(), error: false });
    } catch (error) {
      setResult({ text: errorText(error), error: true });
    } finally {
      setBusy(false);
      await onChanged();
    }
  }

  const test = async () => {
    await api.testProvider(provider.key);
    return `Connected. ${provider.name} accepted the key.`;
  };

  function save(event: FormEvent) {
    event.preventDefault();
    const field = input.current;
    if (!field?.value) return;
    const secret = field.value;
    field.value = '';
    void perform(provider.credential_testable ? 'Saving and checking the key…' : 'Saving the key…', async () => {
      await api.saveCredential(provider.key, secret);
      return provider.credential_testable ? test() : `Saved. ${provider.name} offers no free way to check a key, so it is first used when you transcribe.`;
    });
  }

  const remove = () => perform('Removing the key…', async () => {
    await api.deleteCredential(provider.key);
    return 'The key was removed from this computer.';
  });

  return (
    <section className="provider-card">
      <div className="section-title">
        <h2>{provider.name}</h2>
        <span>{provider.configured ? 'Key saved' : 'No key saved'}</span>
      </div>
      <dl className="abilities">
        {abilities(provider).map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
      </dl>
      <form onSubmit={save}>
        <label htmlFor={`key-${provider.key}`}>{provider.configured ? `Replace ${credential}` : provider.credential_label}</label>
        {isAccount
          ? <textarea id={`key-${provider.key}`} ref={input} className="secret" rows={3} autoComplete="off" spellCheck={false} placeholder="Paste the whole contents of the JSON key file" required disabled={busy} />
          : <input id={`key-${provider.key}`} ref={input} type="password" autoComplete="off" spellCheck={false} required disabled={busy} />}
        <button className="button primary" disabled={busy}>Save key</button>
        {provider.configured && (
          <>
            {provider.credential_testable && <button type="button" className="button" disabled={busy} onClick={() => perform('Checking the connection…', test)}>Test connection</button>}
            <button type="button" className="button" disabled={busy} onClick={remove}>Remove key</button>
          </>
        )}
      </form>
      <button className="link" onClick={() => void openUrl(DOCUMENTATION[provider.key]).catch(() => undefined)}>{provider.name} setup page</button>
      <p className={result?.error ? 'error-text' : ''} role={result?.error ? 'alert' : 'status'}>
        {result?.text ?? 'The key is kept in Windows Credential Manager and is never shown again.'}
      </p>
    </section>
  );
}

/** Straight from the service's own declaration, so the page cannot promise more than the adapter does. */
export function abilities({ model, live_model, capabilities }: Provider): [string, string][] {
  const languages = capabilities.supported_languages;
  return [
    ['Files', model],
    ['Live text', live_model ?? 'Not available'],
    ['Timestamps', capabilities.segment_timestamps ? 'Yes' : 'No'],
    ['Speaker labels', capabilities.live_diarization ? 'Files and live text' : capabilities.diarization ? 'Files only' : 'No'],
    ['Languages', languages === 'provider-defined' ? 'Detected, or chosen from a list' : languages.map(languageName).join(', ')],
    ...(capabilities.max_duration_seconds ? [['Long recordings', `Sent in parts of under ${capabilities.max_duration_seconds} seconds`] as [string, string]] : []),
  ];
}
