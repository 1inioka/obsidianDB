import os
import statistics
import time
from neo4j import GraphDatabase
from neo4j.exceptions import ConstraintError
import psycopg

POSTGRES_APP_DSN = os.getenv(
    "POSTGRES_APP_DSN",
    "postgresql://obsidian_app:obsidian_app_pass@localhost:5432/obsidiandb",
)
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "obsidian_neo4j_pass")

PG_PATH_SQL = """
WITH RECURSIVE lp AS (
    SELECT id AS cur, ARRAY[id] AS ids, 0 AS depth FROM notes WHERE title = %s
    UNION ALL
    SELECT l.target_note_id, lp.ids || l.target_note_id, lp.depth + 1
    FROM lp JOIN links l ON l.source_note_id = lp.cur
    WHERE l.target_note_id IS NOT NULL AND NOT (l.target_note_id = ANY(lp.ids)) AND lp.depth < 6
)
SELECT lp.depth FROM lp JOIN notes t ON t.id = lp.cur WHERE t.title = %s ORDER BY lp.depth LIMIT 1
"""


def run_demo():
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    pg = psycopg.connect(POSTGRES_APP_DSN)
    try:
        with driver.session() as s:
            c = s.run(
                "CREATE (n:Note {rel_path: '_tmp/crud.md', title: 'CRUD Test', review_state: 'unreviewed', word_count: 10}) "
                "RETURN n.title AS title, n.review_state AS state"
            ).single()
            print(f"[CRUD Create] {dict(c)}")

            try:
                s.run("CREATE (n:Note {rel_path: '_tmp/crud.md', title: 'Dup'})").consume()
            except ConstraintError as exc:
                print(f"[CRUD Validation] Duplicate rejected: {exc.code}")

            r = s.run("MATCH (n:Note {rel_path: '_tmp/crud.md'}) RETURN n.title AS title, n.word_count AS words").single()
            print(f"[CRUD Read] {dict(r)}")

            u = s.run(
                "MATCH (n:Note {rel_path: '_tmp/crud.md'}) SET n.review_state = 'in_progress' "
                "RETURN n.title AS title, n.review_state AS state"
            ).single()
            print(f"[CRUD Update] {dict(u)}")

            s.run("MATCH (n:Note {rel_path: '_tmp/crud.md'}) DETACH DELETE n").consume()
            print("[CRUD Delete] Removed _tmp/crud.md")

            missing = s.run(
                "MATCH (n:Note)-[:BROKEN_LINK]->(m:MissingNote) "
                "RETURN m.title AS missing, count(DISTINCT n) AS mentions ORDER BY mentions DESC LIMIT 3"
            ).data()
            print(f"[Op 1 - MissingNotes] {missing}")

            hub = s.run(
                "MATCH (n:Note) WITH n, count { (n)<-[:LINKS_TO]-() } AS deg ORDER BY deg DESC LIMIT 1 RETURN n.title AS title"
            ).single()["title"]
            hood = s.run(
                "MATCH (a:Note {title: $t})-[:LINKS_TO*1..2]-(b:Note) RETURN count(DISTINCT b) AS cnt", t=hub
            ).single()["cnt"]
            print(f"[Op 2 - 2-hop Neighborhood of {hub!r}] neighbors={hood}")

            sp = s.run(
                "MATCH (a:Note)-[:IN_FOLDER]->(fa:Folder), (b:Note)-[:IN_FOLDER]->(fb:Folder) "
                "WHERE fa.path <> fb.path "
                "MATCH p = shortestPath((a)-[:LINKS_TO*1..6]->(b)) WHERE length(p) >= 2 "
                "RETURN a.title AS src, b.title AS dst, length(p) AS depth, [n IN nodes(p) | n.title] AS path "
                "ORDER BY depth DESC LIMIT 1"
            ).single()
            print(f"[Adv 1 - shortestPath] {dict(sp)}")

            recs = s.run(
                "MATCH (a:Note {title: $t})-[:LINKS_TO]-(common:Note)-[:LINKS_TO]-(b:Note) "
                "WHERE a <> b AND NOT (a)-[:LINKS_TO]-(b) "
                "RETURN b.title AS candidate, count(DISTINCT common) AS shared_links "
                "ORDER BY shared_links DESC, candidate LIMIT 3",
                t=hub,
            ).data()
            print(f"[Adv 2 - Common-Neighbor Recommendations for {hub!r}] {recs}")

            cycles = s.run(
                "MATCH p = (n:Note)-[:LINKS_TO*2..4]->(n) RETURN [x IN nodes(p) | x.title] AS cycle LIMIT 2"
            ).data()
            print(f"[Adv 3 - Directed Cycles] {cycles}")

            src, dst = sp["src"], sp["dst"]
            pg_times, neo_times = [], []
            for _ in range(20):
                t0 = time.perf_counter()
                pg.execute(PG_PATH_SQL, (src, dst)).fetchone()
                pg_times.append((time.perf_counter() - t0) * 1000)
                t1 = time.perf_counter()
                s.run(
                    "MATCH (a:Note {title: $s}), (b:Note {title: $d}) MATCH p = shortestPath((a)-[:LINKS_TO*1..6]->(b)) RETURN length(p)",
                    s=src,
                    d=dst,
                ).single()
                neo_times.append((time.perf_counter() - t1) * 1000)
            print(
                f"[Benchmark {src} -> {dst} (depth={sp['depth']})] "
                f"PG avg={statistics.mean(pg_times):.2f}ms | Neo4j avg={statistics.mean(neo_times):.2f}ms"
            )
    finally:
        pg.close()
        driver.close()


if __name__ == "__main__":
    run_demo()
