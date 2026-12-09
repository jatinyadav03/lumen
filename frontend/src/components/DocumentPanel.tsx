import { useCallback, useEffect, useRef, useState, type DragEvent } from 'react';
import { api, type Doc } from '../lib/api';
import { bytes } from '../lib/format';

interface Props {
  selected: Set<string>;
  onSelectedChange(next: Set<string>): void;
  onDocsChange(docs: Doc[]): void;
}

export function DocumentPanel({ selected, onSelectedChange, onDocsChange }: Props) {
  const [docs, setDocs] = useState<Doc[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(0);
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const refresh = useCallback(async () => {
    try {
      const r = await api<{ documents: Doc[] }>('/documents');
      setDocs(r.documents);
      onDocsChange(r.documents);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [onDocsChange]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Poll while anything is still processing.
  useEffect(() => {
    if (!docs?.some((d) => d.status === 'processing')) return;
    const t = setTimeout(() => void refresh(), 1500);
    return () => clearTimeout(t);
  }, [docs, refresh]);

  async function uploadFiles(files: FileList | File[]) {
    setError(null);
    for (const file of Array.from(files)) {
      setUploading((n) => n + 1);
      try {
        const form = new FormData();
        form.append('file', file);
        await api('/documents', { form });
      } catch (e) {
        setError(`${file.name}: ${(e as Error).message}`);
      } finally {
        setUploading((n) => n - 1);
      }
    }
    await refresh();
  }

  async function remove(doc: Doc) {
    if (!confirm(`Delete "${doc.title}"? Its passages will no longer be searched.`)) return;
    try {
      await api(`/documents/${doc.id}`, { method: 'DELETE' });
      const next = new Set(selected);
      next.delete(doc.id);
      onSelectedChange(next);
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function toggle(id: string) {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onSelectedChange(next);
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    if (e.dataTransfer.files.length) void uploadFiles(e.dataTransfer.files);
  };

  return (
    <aside className="doc-panel">
      <div className="panel-head">
        <h2>Documents</h2>
        {selected.size > 0 && <button className="link small" onClick={() => onSelectedChange(new Set())}>Search all</button>}
      </div>
      <div
        className={`dropzone ${dragging ? 'dragging' : ''}`}
        onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => input.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && input.current?.click()}
      >
        <strong>{uploading ? 'Uploading…' : 'Upload files'}</strong>
        <span className="muted small">PDF, Markdown or text · drop or click</span>
        <input ref={input} type="file" accept=".pdf,.md,.markdown,.txt" multiple hidden onChange={(e) => e.target.files && void uploadFiles(e.target.files)} />
      </div>
      {error && <p className="error small">{error}</p>}
      {docs === null ? (
        <p className="muted small">Loading…</p>
      ) : docs.length === 0 ? (
        <p className="muted small">No documents yet. Upload one to start asking questions.</p>
      ) : (
        <>
          <p className="muted small scope">
            {selected.size === 0 ? 'Searching all documents' : `Searching ${selected.size} selected`}
          </p>
          <ul className="doc-list">
            {docs.map((d) => (
              <li key={d.id} className={selected.has(d.id) ? 'selected' : ''}>
                <label>
                  <input type="checkbox" checked={selected.has(d.id)} disabled={d.status !== 'ready'} onChange={() => toggle(d.id)} />
                  <span className="doc-info">
                    <span className="doc-title">{d.title}</span>
                    <span className="muted small">
                      {d.status === 'ready' && `${d.num_chunks} passages${d.num_pages ? ` · ${d.num_pages} pages` : ''} · ${bytes(d.size_bytes)}`}
                      {d.status === 'processing' && <span className="processing">Processing…</span>}
                      {d.status === 'failed' && <span className="error">{d.error ?? 'Failed'}</span>}
                    </span>
                  </span>
                </label>
                <button className="icon-btn" onClick={() => remove(d)} aria-label={`Delete ${d.title}`} title="Delete">✕</button>
              </li>
            ))}
          </ul>
        </>
      )}
    </aside>
  );
}
