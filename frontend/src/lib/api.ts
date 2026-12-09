export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function errorMessage(data: unknown, status: number): string {
  const detail = (data as { detail?: unknown })?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg);
  return `Request failed (${status})`;
}

/** Fired when the server says the session is no longer valid; the auth provider signs out. */
export const SESSION_EXPIRED = 'lumen:session-expired';

function checkSession(res: Response, path: string) {
  // A 401 from the sign-in endpoints means wrong credentials, not an expired session.
  if (res.status === 401 && !path.startsWith('/auth/')) window.dispatchEvent(new Event(SESSION_EXPIRED));
}

export async function api<T>(path: string, init: { method?: string; body?: unknown; form?: FormData } = {}): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method: init.method ?? (init.body || init.form ? 'POST' : 'GET'),
    credentials: 'same-origin',
    headers: init.body !== undefined ? { 'content-type': 'application/json' } : undefined,
    body: init.form ?? (init.body !== undefined ? JSON.stringify(init.body) : undefined),
  });
  checkSession(res, path);
  if (res.status === 204) return undefined as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, errorMessage(data, res.status));
  return data as T;
}

export interface User { id: string; name: string; email: string }

export interface Doc {
  id: string;
  title: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  status: 'processing' | 'ready' | 'failed';
  error: string | null;
  num_pages: number | null;
  num_chunks: number;
  created_at: string;
}

export interface Source {
  n: number;
  chunk_id: number;
  document_id: string;
  document_title: string;
  page: number | null;
  heading: string | null;
  content: string;
  suspicious: boolean;
  vector_rank: number | null;
  keyword_rank: number | null;
}

export interface DoneEvent {
  answer: string;
  citations: number[];
  grounded: boolean;
  refused: boolean;
  cached: boolean;
  invalid_citations?: number;
  remaining_today?: number;
  metrics: {
    retrieval_ms?: number;
    first_token_ms?: number;
    total_ms: number;
    prompt_tokens: number;
    completion_tokens: number;
    tokens_estimated?: boolean;
    cost_usd: number;
  };
}

export interface AskHandlers {
  onSources(sources: Source[]): void;
  onToken(text: string): void;
  onDone(done: DoneEvent): void;
  onError(message: string): void;
}

/** POST /api/ask and parse the server-sent-event stream (EventSource can't POST). */
export async function askQuestion(question: string, documentIds: string[] | null, h: AskHandlers, signal: AbortSignal) {
  const res = await fetch('/api/ask', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ question, document_ids: documentIds }),
    signal,
  });
  checkSession(res, '/ask');
  if (!res.ok || !res.body) {
    const data = await res.json().catch(() => ({}));
    h.onError(errorMessage(data, res.status));
    return;
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let sep: number;
    while ((sep = buffer.indexOf('\n\n')) !== -1) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      const dataLine = block.split('\n').find((l) => l.startsWith('data: '));
      if (!dataLine) continue;
      const event = JSON.parse(dataLine.slice(6));
      if (event.type === 'sources') h.onSources(event.sources);
      else if (event.type === 'token') h.onToken(event.text);
      else if (event.type === 'done') h.onDone(event);
      else if (event.type === 'error') h.onError(event.message);
    }
  }
}
