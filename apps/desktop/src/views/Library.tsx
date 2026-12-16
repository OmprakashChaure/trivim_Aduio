import { useEffect, useRef, useState } from 'react';
import { Search } from 'lucide-react';
import { PAGE_SIZE, type Api, type Provider, type Recording, type SearchHit } from '../api';
import { PageHeader, RecordingTable } from '../components';
import { formatDate, formatDuration, formatStatus, SOURCE_LABELS } from '../format';

const PERIODS = { '': 'Any time', 1: 'Last 24 hours', 7: 'Last 7 days', 30: 'Last 30 days' };
const STATUSES = ['imported', 'recorded', 'transcribed', 'transcribing', 'transcription_failed'];

type Props = {
  api: Api;
  revision: number;
  focusSearch: number;
  onError: (error: unknown) => void;
  onAdd: () => void;
  onOpen: (id: string, at?: number | null) => void;
};

export function Library({ api, revision, focusSearch, onError, onAdd, onOpen }: Props) {
  const [query, setQuery] = useState('');
  const [filters, setFilters] = useState({ source: '', status: '', provider: '', days: '', sort: 'newest' });
  const [providers, setProviders] = useState<Provider[]>([]);
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [recordings, setRecordings] = useState<Recording[] | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const search = useRef<HTMLInputElement>(null);

  useEffect(() => { api.providers().then(setProviders).catch(onError); }, [api, onError]);
  useEffect(() => { if (focusSearch) search.current?.focus(); }, [focusSearch]);
  useEffect(() => {
    let active = true;
    const timer = setTimeout(() => {
      Promise.all([api.recordings(request(query, filters)), query.trim() ? api.searchTranscripts(query) : []])
        .then(([page, found]) => { if (active) { setRecordings(page); setHasMore(page.length === PAGE_SIZE); setHits(found); } })
        .catch((error) => { if (active) onError(error); });
    }, query ? 200 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [api, revision, query, filters, onError]);

  async function loadMore() {
    try {
      const page = await api.recordings({ ...request(query, filters), offset: recordings?.length });
      setRecordings((current) => [...(current ?? []), ...page]);
      setHasMore(page.length === PAGE_SIZE);
    } catch (error) {
      onError(error);
    }
  }

  const emptyText = query || filters.source || filters.status || filters.provider || filters.days
    ? 'No recordings match by title. Try a different search or filter.'
    : 'Your library is empty. Add a recording to get started.';

  return (
    <>
      <PageHeader title="Library" action={<button className="button primary" onClick={onAdd}>Add recordings</button>}>
        Everything you have added, stored on this computer.
      </PageHeader>
      <div className="filters">
        <label className="search">
          <Search size={17} />
          <span className="visually-hidden">Search titles and transcripts</span>
          <input ref={search} type="search" placeholder="Search titles and transcripts" value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
      </div>
      <div className="filters">
        <label>Source
          <select value={filters.source} onChange={(event) => setFilters({ ...filters, source: event.target.value })}>
            <option value="">All</option>
            {Object.entries(SOURCE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label>Status
          <select value={filters.status} onChange={(event) => setFilters({ ...filters, status: event.target.value })}>
            <option value="">All</option>
            {STATUSES.map((status) => <option key={status} value={status}>{formatStatus(status)}</option>)}
          </select>
        </label>
        <label>Provider
          <select value={filters.provider} onChange={(event) => setFilters({ ...filters, provider: event.target.value })}>
            <option value="">All</option>
            {providers.map((provider) => <option key={provider.key} value={provider.key}>{provider.name}</option>)}
          </select>
        </label>
        <label>Added
          <select value={filters.days} onChange={(event) => setFilters({ ...filters, days: event.target.value })}>
            {['', '1', '7', '30'].map((days) => <option key={days} value={days}>{PERIODS[days as keyof typeof PERIODS]}</option>)}
          </select>
        </label>
        <label>Sort
          <select value={filters.sort} onChange={(event) => setFilters({ ...filters, sort: event.target.value })}>
            <option value="newest">Newest first</option>
            <option value="oldest">Oldest first</option>
            <option value="title">Title</option>
            <option value="longest">Longest</option>
          </select>
        </label>
      </div>
      {recordings && (recordings.length > 0
        ? <RecordingTable recordings={recordings} onOpen={onOpen} />
        : <p className="empty">{emptyText}</p>)}
      {hasMore && <button className="button" onClick={loadMore}>Show more</button>}
      {hits.length > 0 && (
        <section className="hits">
          <h2>Found in transcripts</h2>
          <ul>
            {hits.map((hit) => (
              <li key={hit.transcript_id}>
                <button className="row-title" onClick={() => onOpen(hit.recording_id, hit.start_ms)}>{hit.title}</button>
                <p>{hit.snippet}</p>
                <small>{hit.start_ms !== null && `At ${formatDuration(hit.start_ms)} · `}{formatDate(hit.created_at)}</small>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

type Filters = { source: string; status: string; provider: string; days: string; sort: string };
function request(q: string, { days, ...filters }: Filters) {
  return { q, ...filters, since: days && new Date(Date.now() - Number(days) * 86_400_000).toISOString() };
}
