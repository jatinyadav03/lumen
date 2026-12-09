import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { ms, usd } from '../lib/format';

interface Summary {
  questions: number;
  cache_hits: number;
  errors: number;
  refusals: number;
  ungrounded: number;
  cost_usd: number;
  prompt_tokens: number;
  completion_tokens: number;
  p50_total_ms: number | null;
  p95_total_ms: number | null;
  p50_first_token_ms: number | null;
  p50_retrieval_ms: number | null;
  today: number;
  daily_limit: number;
  model: string;
  embedding_model: string;
}

interface Recent {
  question: string;
  cache_hit: boolean;
  total_ms: number | null;
  cost_usd: number;
  grounded: boolean | null;
  refused: boolean | null;
  error: string | null;
  created_at: string;
}

export function StatsPage() {
  const [data, setData] = useState<{ summary: Summary; recent: Recent[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<{ summary: Summary; recent: Recent[] }>('/stats').then(setData, (e) => setError(e.message));
  }, []);
  if (error) return <main className="page"><p className="error">{error}</p></main>;
  if (!data) return <main className="page"><p className="muted">Loading…</p></main>;
  const s = data.summary;
  const pct = (n: number) => (s.questions ? `${Math.round((n / s.questions) * 100)}%` : '–');
  const tiles: [string, string, string?][] = [
    ['Questions asked', String(s.questions), `${s.today} of ${s.daily_limit} today`],
    ['Cache hit rate', pct(s.cache_hits), `${s.cache_hits} answered for free`],
    ['Median total time', ms(s.p50_total_ms), `p95 ${ms(s.p95_total_ms)}`],
    ['Median first word', ms(s.p50_first_token_ms), `search ${ms(s.p50_retrieval_ms)}`],
    ['Total cost', usd(s.cost_usd), `${(s.prompt_tokens + s.completion_tokens).toLocaleString()} tokens`],
    ['Refused (not in docs)', pct(s.refusals), `${s.ungrounded} unverified answers`],
  ];
  return (
    <main className="page">
      <h1>Usage</h1>
      <p className="muted">Answer model: {s.model} · Embedding model: {s.embedding_model}</p>
      <div className="tiles">
        {tiles.map(([label, value, sub]) => (
          <div key={label} className="tile">
            <span className="muted small">{label}</span>
            <strong>{value}</strong>
            {sub && <span className="muted small">{sub}</span>}
          </div>
        ))}
      </div>
      <h2>Recent questions</h2>
      {data.recent.length === 0 ? (
        <p className="muted">No questions yet.</p>
      ) : (
        <table className="recent">
          <thead>
            <tr><th>Question</th><th>Time</th><th>Cost</th><th>Result</th></tr>
          </thead>
          <tbody>
            {data.recent.map((r, i) => (
              <tr key={i}>
                <td>{r.question}</td>
                <td>{r.cache_hit ? 'cached' : ms(r.total_ms)}</td>
                <td>{usd(r.cost_usd)}</td>
                <td>{r.error ? 'error' : r.refused ? 'not found' : r.grounded ? 'cited' : 'unverified'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}
