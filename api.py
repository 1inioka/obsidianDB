import os
import re
from typing import Literal
from fastapi import FastAPI, HTTPException, Query
from neo4j import GraphDatabase
import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

POSTGRES_APP_DSN = os.getenv(
    "POSTGRES_APP_DSN",
    "postgresql://obsidian_app:obsidian_app_pass@localhost:5432/obsidiandb",
)
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "obsidian_neo4j_pass")

app = FastAPI(title="obsidianDB", version="0.1.0")


class NoteCreate(BaseModel):
    rel_path: str = Field(min_length=1, max_length=400)
    title: str = Field(min_length=1, max_length=200)
    folder: str = Field(default="/", min_length=1, max_length=200)
    review_state: Literal["unreviewed", "in_progress", "mastered"] = "unreviewed"
    body: str = ""
    tags: list[str] = Field(default_factory=list)


class NoteUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    review_state: Literal["unreviewed", "in_progress", "mastered"] | None = None
    body: str | None = None


def _pg():
    return psycopg.connect(POSTGRES_APP_DSN, row_factory=dict_row)


def _neo():
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


@app.get("/health")
def health():
    pg_ok, neo_ok = False, False
    try:
        with _pg() as conn:
            conn.execute("SELECT 1")
            pg_ok = True
    except Exception:
        pg_ok = False
    drv = _neo()
    try:
        with drv.session() as s:
            s.run("RETURN 1").single()
            neo_ok = True
    except Exception:
        neo_ok = False
    finally:
        drv.close()
    return {"status": "ok" if (pg_ok and neo_ok) else "degraded", "postgres": pg_ok, "neo4j": neo_ok}


@app.get("/notes")
def list_notes(
    folder: str | None = None,
    review_state: str | None = None,
    tag: str | None = None,
    limit: int = Query(default=25, ge=1, le=200),
):
    clauses, params = [], []
    if folder:
        clauses.append("f.path = %s")
        params.append(folder)
    if review_state:
        clauses.append("n.review_state = %s")
        params.append(review_state)
    if tag:
        clauses.append(
            "EXISTS (SELECT 1 FROM note_tags nt JOIN tags t ON t.id = nt.tag_id "
            "WHERE nt.note_id = n.id AND t.name = %s)"
        )
        params.append(tag.lower())
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(limit)
    with _pg() as conn:
        rows = conn.execute(
            f"SELECT n.id, n.rel_path, n.title, coalesce(f.path, '/') AS folder, "
            f"n.review_state, n.word_count, n.review_count "
            f"FROM notes n LEFT JOIN folders f ON f.id = n.folder_id "
            f"{where_sql} ORDER BY n.id LIMIT %s",
            params,
        ).fetchall()
    return {"items": rows, "count": len(rows)}


@app.post("/notes", status_code=201)
def create_note(payload: NoteCreate):
    words = len(re.findall(r"\S+", payload.body))
    try:
        with _pg() as conn:
            with conn.transaction():
                f_row = conn.execute(
                    "INSERT INTO folders (path) VALUES (%s) "
                    "ON CONFLICT (path) DO UPDATE SET path = EXCLUDED.path RETURNING id",
                    (payload.folder.strip(),),
                ).fetchone()
                note = conn.execute(
                    "INSERT INTO notes (rel_path, title, folder_id, review_state, word_count, body) "
                    "VALUES (%s, %s, %s, %s, %s, %s) "
                    "RETURNING id, rel_path, title, review_state, word_count",
                    (payload.rel_path.strip(), payload.title.strip(), f_row["id"], payload.review_state, words, payload.body),
                ).fetchone()
                for tg in {t.strip().lower() for t in payload.tags if t.strip()}:
                    t_row = conn.execute(
                        "INSERT INTO tags (name) VALUES (%s) "
                        "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id",
                        (tg,),
                    ).fetchone()
                    conn.execute(
                        "INSERT INTO note_tags (note_id, tag_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (note["id"], t_row["id"]),
                    )
        return note
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="Note with this rel_path already exists")
    except psycopg.Error as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.patch("/notes/{note_id}")
def update_note(note_id: int, payload: NoteUpdate):
    try:
        with _pg() as conn:
            with conn.transaction():
                existing = conn.execute("SELECT id, review_state FROM notes WHERE id = %s", (note_id,)).fetchone()
                if not existing:
                    raise HTTPException(status_code=404, detail="Note not found")
                if payload.review_state and payload.review_state != existing["review_state"]:
                    conn.execute("CALL set_note_state(%s, %s)", (note_id, payload.review_state))
                updates, params = [], []
                if payload.title is not None:
                    updates.append("title = %s")
                    params.append(payload.title.strip())
                if payload.body is not None:
                    updates.append("body = %s")
                    params.append(payload.body)
                    updates.append("word_count = %s")
                    params.append(len(re.findall(r"\S+", payload.body)))
                if updates:
                    params.append(note_id)
                    conn.execute(f"UPDATE notes SET {', '.join(updates)} WHERE id = %s", params)
                return conn.execute(
                    "SELECT id, rel_path, title, review_state, word_count, review_count FROM notes WHERE id = %s",
                    (note_id,),
                ).fetchone()
    except HTTPException:
        raise
    except psycopg.Error as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/notes/{note_id}")
def delete_note(note_id: int):
    with _pg() as conn:
        with conn.transaction():
            row = conn.execute("DELETE FROM notes WHERE id = %s RETURNING id, title", (note_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Note not found")
    return {"deleted": row}


@app.get("/notes/search")
def search_notes(q: str = Query(min_length=1, max_length=200), limit: int = Query(default=10, ge=1, le=50)):
    with _pg() as conn:
        rows = conn.execute(
            "SELECT id, title, review_state, ROUND(similarity(title, %s)::numeric, 3) AS sim "
            "FROM notes "
            "WHERE similarity(title, %s) > 0.2 OR title ILIKE %s OR body ILIKE %s "
            "ORDER BY sim DESC, title LIMIT %s",
            (q, q, f"%{q}%", f"%{q}%", limit),
        ).fetchall()
    return {"query": q, "items": rows}


@app.get("/graph/path")
def graph_path(from_title: str = Query(min_length=1), to_title: str = Query(min_length=1)):
    drv = _neo()
    try:
        with drv.session() as s:
            row = s.run(
                "MATCH (a:Note), (b:Note) "
                "WHERE toLower(a.title) = toLower($src) AND toLower(b.title) = toLower($dst) "
                "MATCH p = shortestPath((a)-[:LINKS_TO*1..8]->(b)) "
                "RETURN length(p) AS depth, [n IN nodes(p) | n.title] AS path",
                src=from_title.strip(),
                dst=to_title.strip(),
            ).single()
        if not row:
            raise HTTPException(status_code=404, detail="No path found")
        return dict(row)
    finally:
        drv.close()


@app.get("/graph/recommendations/{title}")
def graph_recommendations(title: str, limit: int = Query(default=5, ge=1, le=20)):
    drv = _neo()
    try:
        with drv.session() as s:
            rows = s.run(
                "MATCH (a:Note)-[:LINKS_TO]-(common:Note)-[:LINKS_TO]-(b:Note) "
                "WHERE toLower(a.title) = toLower($title) AND a <> b AND NOT (a)-[:LINKS_TO]-(b) "
                "RETURN b.title AS candidate, count(DISTINCT common) AS shared_links, "
                "       collect(DISTINCT common.title) AS via_notes "
                "ORDER BY shared_links DESC, candidate LIMIT $limit",
                title=title.strip(),
                limit=limit,
            ).data()
        return {"source": title, "recommendations": rows}
    finally:
        drv.close()


@app.get("/graph/missing")
def graph_missing(limit: int = Query(default=10, ge=1, le=50)):
    drv = _neo()
    try:
        with drv.session() as s:
            rows = s.run(
                "MATCH (n:Note)-[:BROKEN_LINK]->(m:MissingNote) "
                "RETURN m.title AS missing_title, count(DISTINCT n) AS mentions, collect(DISTINCT n.title) AS mentioned_in "
                "ORDER BY mentions DESC, missing_title LIMIT $limit",
                limit=limit,
            ).data()
        return {"items": rows}
    finally:
        drv.close()
