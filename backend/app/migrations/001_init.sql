CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email         text NOT NULL,
  name          text NOT NULL,
  password_hash text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX users_email_idx ON users (lower(email));

CREATE TABLE documents (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title        text NOT NULL,
  filename     text NOT NULL,
  mime_type    text NOT NULL,
  size_bytes   integer NOT NULL,
  content_hash text NOT NULL,
  status       text NOT NULL DEFAULT 'processing' CHECK (status IN ('processing', 'ready', 'failed')),
  error        text,
  num_pages    integer,
  num_chunks   integer NOT NULL DEFAULT 0,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX documents_user_idx ON documents (user_id, created_at DESC);
-- Same file uploaded twice by the same user is detected and reused.
CREATE UNIQUE INDEX documents_user_hash_idx ON documents (user_id, content_hash);

CREATE TABLE chunks (
  id          bigserial PRIMARY KEY,
  document_id uuid NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  -- Denormalised so retrieval can filter by owner without a join.
  user_id     uuid NOT NULL,
  ordinal     integer NOT NULL,
  page        integer,
  heading     text,
  content     text NOT NULL,
  token_count integer NOT NULL,
  suspicious  boolean NOT NULL DEFAULT false,
  embedding   vector({EMBEDDING_DIM}) NOT NULL,
  tsv         tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', coalesce(heading, '')), 'A') ||
                setweight(to_tsvector('english', content), 'B')) STORED
);
CREATE INDEX chunks_doc_idx ON chunks (document_id, ordinal);
CREATE INDEX chunks_user_idx ON chunks (user_id);
CREATE INDEX chunks_tsv_idx ON chunks USING gin (tsv);
CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE embedding_cache (
  key        text PRIMARY KEY,           -- sha256(model + text)
  embedding  vector({EMBEDDING_DIM}) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE answer_cache (
  key        text PRIMARY KEY,           -- sha256(question, document set + versions, model, prompt version)
  user_id    uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  answer     text NOT NULL,
  sources    jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE query_logs (
  id                bigserial PRIMARY KEY,
  user_id           uuid REFERENCES users(id) ON DELETE CASCADE,
  question          text NOT NULL,
  answer            text,
  model             text NOT NULL,
  cache_hit         boolean NOT NULL DEFAULT false,
  retrieval_ms      integer,
  first_token_ms    integer,
  total_ms          integer,
  prompt_tokens     integer NOT NULL DEFAULT 0,
  completion_tokens integer NOT NULL DEFAULT 0,
  cost_usd          numeric(12, 6) NOT NULL DEFAULT 0,
  num_sources       integer NOT NULL DEFAULT 0,
  grounded          boolean,
  refused           boolean,
  error             text,
  created_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX query_logs_user_day_idx ON query_logs (user_id, created_at DESC);
CREATE INDEX query_logs_day_idx ON query_logs (created_at DESC);
