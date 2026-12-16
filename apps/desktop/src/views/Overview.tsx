import { useEffect, useState } from 'react';
import { ArrowRight, FolderOpen } from 'lucide-react';
import type { Api, Provider, Recording, Summary } from '../api';
import { RecordingTable } from '../components';
import { formatTotal } from '../format';
import mark from '../assets/trivim-mark.png';

type Props = {
  api: Api;
  revision: number;
  onError: (error: unknown) => void;
  onChoose: () => void;
  onOpen: (id: string) => void;
  onNavigate: (view: 'library' | 'live' | 'providers') => void;
};

export function Overview({ api, revision, onError, onChoose, onOpen, onNavigate }: Props) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [providers, setProviders] = useState<Provider[] | null>(null);
  const [recent, setRecent] = useState<Recording[]>([]);

  useEffect(() => {
    let active = true;
    Promise.all([api.summary(), api.recordings({ limit: 5 }), api.providers()])
      .then(([nextSummary, nextRecent, nextProviders]) => {
        if (!active) return;
        setSummary(nextSummary);
        setRecent(nextRecent);
        setProviders(nextProviders.filter((provider) => provider.configured));
      })
      .catch((error) => { if (active) onError(error); });
    return () => { active = false; };
  }, [api, revision, onError]);

  const providerText = providers === null ? '–' : providers.map((provider) => provider.name).join(', ') || 'Not set up';

  return (
    <>
      <section className="hero">
        <div>
          <h1>Turn conversations into <em>clear thinking.</em></h1>
          <p>Bring in a recording or capture one live, and keep it in your own library, on this computer.</p>
          <div className="hero-actions">
            <button className="button accent" onClick={onChoose}><FolderOpen size={18} />Choose files</button>
            <button className="text-button" onClick={() => onNavigate('live')}>Live capture <ArrowRight size={16} /></button>
          </div>
        </div>
        <img src={mark} alt="" />
      </section>

      <dl className="figures">
        <div><dt>Recordings</dt><dd>{summary?.recordings ?? '–'}</dd></div>
        <div><dt>Audio in your library</dt><dd>{summary ? formatTotal(summary.duration_ms) : '–'}</dd></div>
        <div>
          <dt>Transcription provider</dt>
          <dd>{providerText}</dd>
          <dd className="figure-link"><button className="link" onClick={() => onNavigate('providers')}>See providers</button></dd>
        </div>
      </dl>

      <section>
        <div className="section-title">
          <h2>Recent recordings</h2>
          {recent.length > 0 && <button className="link" onClick={() => onNavigate('library')}>Open library</button>}
        </div>
        {recent.length > 0
          ? <RecordingTable recordings={recent} onOpen={onOpen} />
          : summary && <p className="empty">Nothing here yet. Choose an audio or video file and it will appear in this list.</p>}
      </section>
    </>
  );
}
