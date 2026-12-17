CREATE CONSTRAINT note_rel_path_uniq IF NOT EXISTS
FOR (n:Note) REQUIRE n.rel_path IS UNIQUE;

CREATE CONSTRAINT folder_path_uniq IF NOT EXISTS
FOR (f:Folder) REQUIRE f.path IS UNIQUE;

CREATE CONSTRAINT tag_name_uniq IF NOT EXISTS
FOR (t:Tag) REQUIRE t.name IS UNIQUE;

CREATE CONSTRAINT missing_note_title_uniq IF NOT EXISTS
FOR (m:MissingNote) REQUIRE m.title IS UNIQUE;

CREATE INDEX note_title_idx IF NOT EXISTS
FOR (n:Note) ON (n.title);

CREATE FULLTEXT INDEX note_fulltext_idx IF NOT EXISTS
FOR (n:Note) ON EACH [n.title, n.body];
