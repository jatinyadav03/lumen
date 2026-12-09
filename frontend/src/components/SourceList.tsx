import { useEffect, useRef, useState } from 'react';
import type { Source } from '../lib/api';

export function SourceList({ sources, cited, highlight }: { sources: Source[]; cited: number[]; highlight: number | null }) {
  if (sources.length === 0) return null;
  return (
    <details className="sources" open={highlight !== null || undefined}>
      <summary>
        {sources.length} source{sources.length === 1 ? '' : 's'} retrieved
        {cited.length > 0 && <span className="muted"> · {cited.length} cited</span>}
      </summary>
      <ol>
        {sources.map((s) => (
          <SourceCard key={s.chunk_id} source={s} cited={cited.includes(s.n)} highlighted={highlight === s.n} />
        ))}
      </ol>
    </details>
  );
}

function SourceCard({ source: s, cited, highlighted }: { source: Source; cited: boolean; highlighted: boolean }) {
  const ref = useRef<HTMLLIElement>(null);
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    if (highlighted) {
      ref.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      setExpanded(true);
    }
  }, [highlighted]);
  const long = s.content.length > 320;
  return (
    <li ref={ref} className={`source ${highlighted ? 'highlight' : ''} ${cited ? 'cited' : ''}`}>
      <div className="source-head">
        <span className="source-n">{s.n}</span>
        <strong>{s.document_title}</strong>
        {s.page && <span className="muted">p. {s.page}</span>}
        {s.heading && <span className="muted section">{s.heading}</span>}
        <span className="spacer" />
        {s.suspicious && (
          <span className="badge warn" title="This passage contains text that looks like instructions to the AI. It was treated as data.">
            possible injection
          </span>
        )}
        <span className="ranks" title="Rank in vector (meaning) search and keyword search">
          {s.vector_rank ? `vec #${s.vector_rank}` : 'vec –'} · {s.keyword_rank ? `kw #${s.keyword_rank}` : 'kw –'}
        </span>
      </div>
      <p className="source-text">{expanded || !long ? s.content : `${s.content.slice(0, 320)}…`}</p>
      {long && (
        <button className="link small" onClick={() => setExpanded((e) => !e)}>{expanded ? 'Show less' : 'Show more'}</button>
      )}
    </li>
  );
}
