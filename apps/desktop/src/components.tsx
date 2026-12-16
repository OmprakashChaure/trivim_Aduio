import { useEffect, useRef, type ReactNode } from 'react';
import type { Recording } from './api';
import { formatDate, formatDuration, formatStatus, SOURCE_LABELS } from './format';

export function PageHeader({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        {children && <p>{children}</p>}
      </div>
      {action}
    </header>
  );
}

export function RecordingTable({ recordings, onOpen }: { recordings: Recording[]; onOpen: (id: string) => void }) {
  return (
    <table className="recordings">
      <thead>
        <tr><th>Title</th><th>Source</th><th>Length</th><th>Status</th><th>Model</th><th>Added</th></tr>
      </thead>
      <tbody>
        {recordings.map((recording) => (
          <tr key={recording.id} onClick={() => onOpen(recording.id)}>
            <td>
              <button className="row-title" title={recording.title} onClick={(event) => { event.stopPropagation(); onOpen(recording.id); }}>
                {recording.title}
              </button>
            </td>
            <td>{SOURCE_LABELS[recording.source_type]}</td>
            <td className="number">{formatDuration(recording.duration_ms)}</td>
            <td>{formatStatus(recording.status)}</td>
            <td>{recording.model ?? '–'}</td>
            <td>{formatDate(recording.created_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

type ConfirmProps = {
  title: string;
  children: ReactNode;
  confirmLabel: string;
  busyLabel: string;
  tone: 'danger' | 'primary';
  busy: boolean;
  error: string;
  onConfirm: () => void;
  onCancel: () => void;
};

export function ConfirmDialog({ title, children, confirmLabel, busyLabel, tone, busy, error, onConfirm, onCancel }: ConfirmProps) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return (
    <dialog ref={ref} className={tone} aria-labelledby="confirm-title" onCancel={(event) => { event.preventDefault(); if (!busy) onCancel(); }}>
      <h2 id="confirm-title">{title}</h2>
      <p>{children}</p>
      {error && <p className="error-text" role="alert">{error}</p>}
      <div className="dialog-actions">
        <button className="button" onClick={onCancel} disabled={busy}>Cancel</button>
        <button className={`button ${tone}`} onClick={onConfirm} disabled={busy}>{busy ? busyLabel : confirmLabel}</button>
      </div>
    </dialog>
  );
}
