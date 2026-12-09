import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { askQuestion, type Doc, type DoneEvent, type Source } from '../lib/api';
import { ms, usd } from '../lib/format';
import { AnswerText } from '../components/AnswerText';
import { SourceList } from '../components/SourceList';
import { DocumentPanel } from '../components/DocumentPanel';

interface Turn {
  id: number;
  question: string;
  sources: Source[];
  text: string;
  done: DoneEvent | null;
  error: string | null;
  highlight: number | null;
}

const EXAMPLES = ['Summarise the key points', 'What are the main deadlines?', 'What does it say about costs?'];

export function AskPage() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [docs, setDocs] = useState<Doc[]>([]);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const nextId = useRef(1);

  const onDocsChange = useCallback((d: Doc[]) => setDocs(d), []);
  const hasReady = docs.some((d) => d.status === 'ready');

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [turns]);
  useEffect(() => () => abort.current?.abort(), []);

  const update = (id: number, patch: (t: Turn) => Partial<Turn>) =>
    setTurns((ts) => ts.map((t) => (t.id === id ? { ...t, ...patch(t) } : t)));

  async function submit(e?: FormEvent, preset?: string) {
    e?.preventDefault();
    const q = (preset ?? question).trim();
    if (q.length < 2 || busy) return;
    const id = nextId.current++;
    setTurns((ts) => [...ts, { id, question: q, sources: [], text: '', done: null, error: null, highlight: null }]);
    setQuestion('');
    setBusy(true);
    abort.current = new AbortController();
    try {
      await askQuestion(
        q,
        selected.size ? [...selected] : null,
        {
          onSources: (sources) => update(id, () => ({ sources })),
          onToken: (text) => update(id, (t) => ({ text: t.text + text })),
          onDone: (done) => update(id, () => ({ done, text: done.answer })),
          onError: (error) => update(id, () => ({ error })),
        },
        abort.current.signal,
      );
    } catch (err) {
      if ((err as Error).name !== 'AbortError') update(id, () => ({ error: 'Connection lost. Please try again.' }));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="ask-layout">
      <DocumentPanel selected={selected} onSelectedChange={setSelected} onDocsChange={onDocsChange} />
      <main className="conversation">
        {turns.length === 0 ? (
          <div className="empty-state">
            <h1>Ask your documents</h1>
            <p className="muted">
              Answers come only from your files, with numbered citations you can click to see the exact passage.
            </p>
            {hasReady && (
              <div className="examples">
                {EXAMPLES.map((ex) => (
                  <button key={ex} className="chip" onClick={() => void submit(undefined, ex)}>{ex}</button>
                ))}
              </div>
            )}
          </div>
        ) : (
          <div className="turns">
            {turns.map((t) => (
              <TurnView key={t.id} turn={t} onCite={(n) => update(t.id, () => ({ highlight: n }))} />
            ))}
            <div ref={bottom} />
          </div>
        )}
        <form className="ask-form" onSubmit={submit}>
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                void submit();
              }
            }}
            placeholder={hasReady ? 'Ask a question about your documents…' : 'Upload a document first'}
            disabled={!hasReady}
            maxLength={1000}
            rows={2}
            aria-label="Question"
          />
          {busy ? (
            <button type="button" className="btn" onClick={() => abort.current?.abort()}>Stop</button>
          ) : (
            <button className="btn primary" disabled={!hasReady || question.trim().length < 2}>Ask</button>
          )}
        </form>
      </main>
    </div>
  );
}

function TurnView({ turn: t, onCite }: { turn: Turn; onCite: (n: number) => void }) {
  const streaming = !t.done && !t.error;
  const valid = (n: number) => n >= 1 && n <= t.sources.length;
  return (
    <article className="turn">
      <div className="question">{t.question}</div>
      <div className="answer">
        {t.text ? (
          <AnswerText text={t.text} onCite={onCite} valid={valid} />
        ) : streaming ? (
          <p className="muted">{t.sources.length ? 'Writing answer…' : 'Searching your documents…'}</p>
        ) : null}
        {streaming && t.text && <span className="cursor" aria-hidden />}
        {t.error && <p className="error">{t.error}</p>}
        {t.done && <Meta done={t.done} />}
        <SourceList sources={t.sources} cited={t.done?.citations ?? []} highlight={t.highlight} />
      </div>
    </article>
  );
}

function Meta({ done }: { done: DoneEvent }) {
  const m = done.metrics;
  return (
    <div className="meta">
      {done.cached ? (
        <span className="badge">cached · {ms(m.total_ms)}</span>
      ) : (
        <>
          <span title="Time to retrieve passages">search {ms(m.retrieval_ms)}</span>
          <span title="Time until the first word appeared">first word {ms(m.first_token_ms)}</span>
          <span title="Total time">total {ms(m.total_ms)}</span>
          <span title={m.tokens_estimated ? 'Estimated' : 'Reported by the provider'}>
            {m.prompt_tokens + m.completion_tokens} tokens
          </span>
          <span>{usd(m.cost_usd)}</span>
        </>
      )}
      {!done.grounded && !done.refused && (
        <span className="badge warn" title="The answer has no valid citations, so it may not be supported by your documents">
          unverified
        </span>
      )}
      {done.remaining_today !== undefined && done.remaining_today <= 10 && (
        <span className="muted">{done.remaining_today} questions left today</span>
      )}
    </div>
  );
}
