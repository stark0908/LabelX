-- Enable UUID generation
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ── Videos ────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS videos (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    name            TEXT        NOT NULL,
    source_path     TEXT        NOT NULL,
    input_type      TEXT        NOT NULL CHECK (input_type IN ('video', 'image_sequence')),
    status          TEXT        NOT NULL DEFAULT 'pending'
                                CHECK (status IN ('pending', 'processing', 'done', 'failed')),
    interval_sec    FLOAT       NOT NULL DEFAULT 5.0,
    frame_count     INT,
    error_msg       TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ── Frames ────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS frames (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    video_id        UUID        NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
    frame_index     INT         NOT NULL,
    timestamp_sec   FLOAT,                          -- NULL for image sequences
    file_path       TEXT        NOT NULL,            -- data/frames/<video_id>/<idx>.jpg
    width           INT,
    height          INT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_frames_video ON frames(video_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_frames_video_idx ON frames(video_id, frame_index);

-- ── Embeddings ────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS embeddings (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    frame_id        UUID        NOT NULL REFERENCES frames(id) ON DELETE CASCADE,
    model_version   TEXT        NOT NULL,
    dim             INT         NOT NULL,
    vector          BYTEA       NOT NULL,            -- float32 raw bytes
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_embeddings_frame ON embeddings(frame_id, model_version);

-- ── Annotations ───────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS annotations (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    frame_id        UUID        NOT NULL REFERENCES frames(id) ON DELETE CASCADE,
    label           TEXT        NOT NULL DEFAULT 'object',
    -- normalized coordinates [0, 1] relative to frame dimensions
    x               FLOAT       NOT NULL,
    y               FLOAT       NOT NULL,
    w               FLOAT       NOT NULL,
    h               FLOAT       NOT NULL,
    confidence      FLOAT       NOT NULL DEFAULT 1.0,
    source          TEXT        NOT NULL DEFAULT 'manual'
                                CHECK (source IN ('auto', 'manual')),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_annotations_frame ON annotations(frame_id);
