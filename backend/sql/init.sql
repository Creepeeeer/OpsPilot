CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS knowledge_document (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_key varchar(128) NOT NULL UNIQUE,
    title varchar(200) NOT NULL,
    content text NOT NULL,
    content_hash char(64) NOT NULL,
    pipeline_key varchar(255) NOT NULL,
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS knowledge_chunk (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES knowledge_document(id) ON DELETE CASCADE,
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    section_path text NOT NULL,
    body text NOT NULL,
    embedding vector({dimension}) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(document_id, ordinal)
);
CREATE TABLE IF NOT EXISTS knowledge_generation (
    singleton boolean PRIMARY KEY CHECK (singleton),
    version bigint NOT NULL
);
INSERT INTO knowledge_generation VALUES (true, 0) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS diagnosis_trace (
    request_id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL
);
