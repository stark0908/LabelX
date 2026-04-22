-- db/migrate_v2.sql
-- Run this once on an existing database to add the new columns.
-- Safe to run multiple times (IF NOT EXISTS).

ALTER TABLE frames  ADD COLUMN IF NOT EXISTS is_sampled      BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE videos  ADD COLUMN IF NOT EXISTS yolo_model_path TEXT;

-- Index for fast "get sampled frames" queries
CREATE INDEX IF NOT EXISTS idx_frames_sampled ON frames(video_id, is_sampled);
