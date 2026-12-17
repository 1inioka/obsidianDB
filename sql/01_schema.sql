CREATE EXTENSION IF NOT EXISTS pg_trgm;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'obsidian_app') THEN
        CREATE ROLE obsidian_app LOGIN PASSWORD 'obsidian_app_pass';
    END IF;
END
$$;

CREATE TABLE folders (
    id SERIAL PRIMARY KEY,
    path TEXT NOT NULL UNIQUE
);

CREATE TABLE notes (
    id SERIAL PRIMARY KEY,
    rel_path TEXT NOT NULL UNIQUE CHECK (length(trim(rel_path)) > 0),
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    folder_id INT REFERENCES folders(id) ON DELETE SET NULL,
    review_state TEXT NOT NULL DEFAULT 'unreviewed' CHECK (review_state IN ('unreviewed', 'in_progress', 'mastered')),
    word_count INT NOT NULL DEFAULT 0 CHECK (word_count >= 0),
    review_count INT NOT NULL DEFAULT 0 CHECK (review_count >= 0),
    note_date DATE,
    body TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE tags (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0)
);

CREATE TABLE note_tags (
    note_id INT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    tag_id INT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    PRIMARY KEY (note_id, tag_id)
);

CREATE TABLE links (
    id SERIAL PRIMARY KEY,
    source_note_id INT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    target_note_id INT REFERENCES notes(id) ON DELETE SET NULL,
    raw_target TEXT NOT NULL CHECK (length(trim(raw_target)) > 0),
    CHECK (target_note_id IS NULL OR target_note_id <> source_note_id),
    UNIQUE (source_note_id, raw_target)
);

CREATE TABLE review_log (
    id SERIAL PRIMARY KEY,
    note_id INT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    old_state TEXT,
    new_state TEXT NOT NULL CHECK (new_state IN ('unreviewed', 'in_progress', 'mastered')),
    changed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_notes_folder ON notes(folder_id);
CREATE INDEX idx_notes_title_trgm ON notes USING GIN (title gin_trgm_ops);
CREATE INDEX idx_links_target ON links(target_note_id);

GRANT USAGE ON SCHEMA public TO obsidian_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON folders, notes, tags, note_tags, links TO obsidian_app;
GRANT SELECT, INSERT ON review_log TO obsidian_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO obsidian_app;
