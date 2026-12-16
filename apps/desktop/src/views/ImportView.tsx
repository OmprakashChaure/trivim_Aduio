import { Check, CircleAlert, LoaderCircle, Upload } from 'lucide-react';
import { PageHeader } from '../components';
import { fileName } from '../format';

export type ImportItem = {
  key: number;
  path: string;
  state: 'waiting' | 'working' | 'done' | 'failed';
  message?: string;
  recordingId?: string;
};

const STATE_LABELS = { waiting: 'Waiting', working: 'Checking and copying…', done: 'Added to library', failed: 'Not added' };
const STATE_ICONS = {
  waiting: null,
  working: <LoaderCircle className="spin" size={18} />,
  done: <Check size={18} />,
  failed: <CircleAlert size={18} />,
};

type Props = { items: ImportItem[]; dragging: boolean; onChoose: () => void; onOpen: (id: string) => void };

export function ImportView({ items, dragging, onChoose, onOpen }: Props) {
  return (
    <>
      <PageHeader title="Add recordings">Each file is checked, then copied into your library. Your original stays where it is.</PageHeader>
      <div className={`drop-zone ${dragging ? 'dragging' : ''}`}>
        <Upload size={30} />
        <h2>{dragging ? 'Drop to add' : 'Drop audio or video here'}</h2>
        <p>MP3, WAV, M4A, FLAC, AAC, OGG, MP4, MOV or WEBM, up to 2 GB each</p>
        <button className="button primary" onClick={onChoose}>Choose files</button>
      </div>
      {items.length > 0 && (
        <ul className="import-list" aria-live="polite">
          {items.map((item) => (
            <li key={item.key} className={item.state}>
              <span className="import-icon">{STATE_ICONS[item.state]}</span>
              <div><strong>{fileName(item.path)}</strong><span>{item.message ?? STATE_LABELS[item.state]}</span></div>
              {item.recordingId && <button className="link" onClick={() => onOpen(item.recordingId!)}>Open</button>}
            </li>
          ))}
        </ul>
      )}
      <p className="note">Adding a file does not send it anywhere. To get a transcript, open the recording and choose Transcribe.</p>
    </>
  );
}
