import argparse
from datetime import date, datetime
import os
from pathlib import Path
import re
from neo4j import GraphDatabase
import psycopg
import yaml

POSTGRES_DSN = os.getenv("POSTGRES_DSN", "postgresql://postgres:postgres@localhost:5432/obsidiandb")
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "obsidian_neo4j_pass")
VAULT_PATH = os.getenv("VAULT_PATH", "/vault")
IGNORE_DIRS = {d.strip() for d in os.getenv("IGNORE_DIRS", "").split(",") if d.strip()}

FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.S)
FENCED_CODE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.S)
WIKILINK_RE = re.compile(r"!?\[\[([^\]]+)\]\]")
INLINE_TAG_RE = re.compile(r"(?<![A-Za-z0-9_/#&])#([A-Za-zА-Яа-яЁё0-9_/-]+)")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf", ".mp3", ".mp4"}


def _parse_date(val) -> date | None:
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    if isinstance(val, datetime):
        return val.date()
    if val is None:
        return None
    m = DATE_RE.search(str(val))
    if not m:
        return None
    try:
        return date.fromisoformat(m.group(1))
    except ValueError:
        return None


def _parse_tags(fm_tags, body_no_code: str) -> list[str]:
    tags: set[str] = set()
    if isinstance(fm_tags, list):
        for t in fm_tags:
            clean = str(t).strip().lower().lstrip("#")
            if clean:
                tags.add(clean)
    elif isinstance(fm_tags, str) and fm_tags.strip():
        for t in fm_tags.strip("[]").split(","):
            clean = t.strip().strip('"').strip("'").lower().lstrip("#")
            if clean:
                tags.add(clean)
    for m in INLINE_TAG_RE.finditer(body_no_code):
        clean = m.group(1).lower()
        if clean and not clean.isdigit():
            tags.add(clean)
    return sorted(tags)


def parse_vault(vault_root: str | Path, ignore_dirs: set[str] | None = None) -> tuple[list[dict], set[str]]:
    root = Path(vault_root)
    ignored = ignore_dirs if ignore_dirs is not None else IGNORE_DIRS
    notes: list[dict] = []
    folders: set[str] = {"/"}
    raw_links_map: dict[str, list[str]] = {}

    for path in sorted(root.rglob("*.md")):
        rel_parts = path.relative_to(root).parts
        if any(p.startswith(".") for p in rel_parts) or any(p in ignored for p in rel_parts[:-1]):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        rel_path = path.relative_to(root).as_posix()
        folder = "/".join(rel_parts[:-1]) or "/"
        folders.add(folder)

        fm: dict = {}
        body = text
        m = FRONTMATTER_RE.match(text)
        if m:
            body = text[m.end():]
            try:
                loaded = yaml.safe_load(m.group(1))
                if isinstance(loaded, dict):
                    fm = loaded
            except yaml.YAMLError:
                fm = {}

        body_no_code = FENCED_CODE_RE.sub("", body)
        tags = _parse_tags(fm.get("tags"), body_no_code)
        note_date = _parse_date(fm.get("date") or fm.get("created"))
        word_count = len(re.findall(r"\S+", body))

        targets: list[str] = []
        seen: set[str] = set()
        for inner in WIKILINK_RE.findall(body_no_code):
            t = inner.split("|", 1)[0].split("#", 1)[0].strip()
            if not t or Path(t).suffix.lower() in MEDIA_EXTS or t in seen:
                continue
            seen.add(t)
            targets.append(t)

        raw_links_map[rel_path] = targets
        notes.append({
            "rel_path": rel_path,
            "title": path.stem,
            "folder": folder,
            "word_count": word_count,
            "note_date": note_date,
            "body": body.strip(),
            "tags": tags,
            "links": [],
        })

    lookup: dict[str, str] = {}
    for n in notes:
        lookup.setdefault(n["title"].lower(), n["rel_path"])
        lookup.setdefault(n["rel_path"][:-3].lower(), n["rel_path"])

    for n in notes:
        for t in raw_links_map[n["rel_path"]]:
            resolved = lookup.get(t.lower())
            if resolved == n["rel_path"]:
                continue
            n["links"].append({"raw_target": t, "resolved_rel_path": resolved})

    return notes, folders


def sync_postgres(notes: list[dict], folders: set[str], dsn: str) -> dict:
    with psycopg.connect(dsn) as conn:
        with conn.transaction():
            folder_ids: dict[str, int] = {}
            for f in sorted(folders):
                row = conn.execute(
                    "INSERT INTO folders (path) VALUES (%s) "
                    "ON CONFLICT (path) DO UPDATE SET path = EXCLUDED.path RETURNING id",
                    (f,),
                ).fetchone()
                folder_ids[f] = row[0]

            tag_ids: dict[str, int] = {}
            for t in sorted({tg for n in notes for tg in n["tags"]}):
                row = conn.execute(
                    "INSERT INTO tags (name) VALUES (%s) "
                    "ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id",
                    (t,),
                ).fetchone()
                tag_ids[t] = row[0]

            note_ids: dict[str, int] = {}
            for n in notes:
                row = conn.execute(
                    "INSERT INTO notes (rel_path, title, folder_id, word_count, note_date, body) "
                    "VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (rel_path) DO UPDATE SET "
                    "title = EXCLUDED.title, folder_id = EXCLUDED.folder_id, "
                    "word_count = EXCLUDED.word_count, note_date = EXCLUDED.note_date, body = EXCLUDED.body "
                    "RETURNING id",
                    (n["rel_path"], n["title"], folder_ids[n["folder"]], n["word_count"], n["note_date"], n["body"]),
                ).fetchone()
                note_ids[n["rel_path"]] = row[0]

            total_links, broken = 0, 0
            for n in notes:
                nid = note_ids[n["rel_path"]]
                conn.execute("DELETE FROM note_tags WHERE note_id = %s", (nid,))
                for t in n["tags"]:
                    conn.execute(
                        "INSERT INTO note_tags (note_id, tag_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                        (nid, tag_ids[t]),
                    )
                conn.execute("DELETE FROM links WHERE source_note_id = %s", (nid,))
                for l in n["links"]:
                    tid = note_ids.get(l["resolved_rel_path"]) if l["resolved_rel_path"] else None
                    if tid == nid:
                        continue
                    total_links += 1
                    if tid is None:
                        broken += 1
                    conn.execute(
                        "INSERT INTO links (source_note_id, target_note_id, raw_target) "
                        "VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                        (nid, tid, l["raw_target"]),
                    )
    return {"notes": len(notes), "links": total_links, "broken_links": broken}


def sync_neo4j(notes: list[dict], uri: str, user: str, password: str) -> dict:
    driver = GraphDatabase.driver(uri, auth=(user, password))
    try:
        cfile = Path(__file__).resolve().parent / "nosql" / "01_constraints.cypher"
        with driver.session() as session:
            for stmt in [s.strip() for s in cfile.read_text(encoding="utf-8").split(";") if s.strip()]:
                session.run(stmt)

            session.run(
                "UNWIND $rows AS r "
                "MERGE (n:Note {rel_path: r.rel_path}) "
                "SET n.title = r.title, n.word_count = r.word_count, n.body = r.body, "
                "    n.review_state = coalesce(n.review_state, 'unreviewed') "
                "WITH n, r "
                "OPTIONAL MATCH (n)-[old_f:IN_FOLDER]->() DELETE old_f "
                "WITH n, r "
                "MERGE (f:Folder {path: r.folder}) MERGE (n)-[:IN_FOLDER]->(f) "
                "WITH n, r "
                "OPTIONAL MATCH (n)-[old_t:HAS_TAG]->() DELETE old_t "
                "WITH n, r "
                "FOREACH (tg IN r.tags | MERGE (t:Tag {name: tg}) MERGE (n)-[:HAS_TAG]->(t))",
                rows=[{k: n[k] for k in ("rel_path", "title", "folder", "word_count", "body", "tags")} for n in notes],
            )
            session.run("MATCH (:Note)-[r:LINKS_TO|BROKEN_LINK]->() DELETE r")

            resolved = [
                {"src": n["rel_path"], "dst": l["resolved_rel_path"]}
                for n in notes for l in n["links"] if l["resolved_rel_path"]
            ]
            broken = [
                {"src": n["rel_path"], "raw": l["raw_target"]}
                for n in notes for l in n["links"] if not l["resolved_rel_path"]
            ]
            if resolved:
                session.run(
                    "UNWIND $links AS l MATCH (a:Note {rel_path: l.src}), (b:Note {rel_path: l.dst}) "
                    "MERGE (a)-[:LINKS_TO]->(b)",
                    links=resolved,
                )
            if broken:
                session.run(
                    "UNWIND $links AS l MATCH (a:Note {rel_path: l.src}) "
                    "MERGE (m:MissingNote {title: l.raw}) MERGE (a)-[:BROKEN_LINK]->(m)",
                    links=broken,
                )
        return {"notes": len(notes), "resolved_links": len(resolved), "broken_links": len(broken)}
    finally:
        driver.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", default=VAULT_PATH)
    args = ap.parse_args()
    parsed_notes, parsed_folders = parse_vault(args.vault)
    print("PostgreSQL:", sync_postgres(parsed_notes, parsed_folders, POSTGRES_DSN))
    print("Neo4j:", sync_neo4j(parsed_notes, NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD))
