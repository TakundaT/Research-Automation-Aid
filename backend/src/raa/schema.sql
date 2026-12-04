CREATE EXTENSION IF NOT EXISTS vector;
--
CREATE TABLE IF NOT EXISTS papers (
    id          uuid PRIMARY KEY,
    title       text NOT NULL,
    s3_key      text NOT NULL,
    status      text NOT NULL DEFAULT 'uploading',
    error       text,
    num_pages   integer,
    extraction  jsonb,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
--
CREATE TABLE IF NOT EXISTS pages (
    paper_id     uuid NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    page_number  integer NOT NULL,
    content      text NOT NULL,
    PRIMARY KEY (paper_id, page_number)
);
--
CREATE TABLE IF NOT EXISTS chunks (
    id           bigserial PRIMARY KEY,
    paper_id     uuid NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    chunk_index  integer NOT NULL,
    page_start   integer NOT NULL,
    page_end     integer NOT NULL,
    content      text NOT NULL,
    embedding    vector(1024) NOT NULL
);
--
CREATE INDEX IF NOT EXISTS chunks_paper_idx ON chunks (paper_id);
--
CREATE INDEX IF NOT EXISTS chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops);
