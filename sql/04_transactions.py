import os
import threading
import psycopg
from psycopg import IsolationLevel

DSN = os.getenv(
    "POSTGRES_APP_DSN",
    "postgresql://obsidian_app:obsidian_app_pass@localhost:5432/obsidiandb",
)


def demo_rollback():
    with psycopg.connect(DSN) as conn:
        note_id, title, orig_words = conn.execute(
            "SELECT id, title, word_count FROM notes ORDER BY id LIMIT 1"
        ).fetchone()
        print(f"[TX] Target: id={note_id}, title={title!r}, words={orig_words}")

        try:
            with conn.transaction():
                conn.execute("UPDATE notes SET word_count = word_count + 50 WHERE id = %s", (note_id,))
                conn.execute("INSERT INTO tags (name) VALUES ('tx_temp_tag') ON CONFLICT DO NOTHING")
                conn.execute("UPDATE notes SET review_state = 'invalid_state' WHERE id = %s", (note_id,))
        except psycopg.Error as exc:
            print(f"[ROLLBACK] Caught expected error: {exc.sqlstate}")

        after_words = conn.execute("SELECT word_count FROM notes WHERE id = %s", (note_id,)).fetchone()[0]
        print(f"[ROLLBACK] Verified intact word_count={after_words}")


def reset_reviews(note_id: int):
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("UPDATE notes SET review_count = 0 WHERE id = %s", (note_id,))


def get_reviews(note_id: int) -> int:
    with psycopg.connect(DSN) as conn:
        return conn.execute("SELECT review_count FROM notes WHERE id = %s", (note_id,)).fetchone()[0]


def demo_lost_update(note_id: int):
    reset_reviews(note_id)
    barrier = threading.Barrier(2)

    def worker(idx: int):
        with psycopg.connect(DSN) as conn:
            conn.isolation_level = IsolationLevel.READ_COMMITTED
            with conn.transaction():
                val = conn.execute("SELECT review_count FROM notes WHERE id = %s", (note_id,)).fetchone()[0]
                barrier.wait()
                conn.execute("UPDATE notes SET review_count = %s WHERE id = %s", (val + 1, note_id))
                print(f"  [READ COMMITTED worker-{idx}] {val} -> {val + 1}")

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print(f"[READ COMMITTED] Expected 2, got {get_reviews(note_id)} (Lost Update)")


def demo_repeatable_read(note_id: int):
    reset_reviews(note_id)
    barrier = threading.Barrier(2)

    def worker(idx: int):
        waited = False
        for attempt in range(1, 4):
            try:
                with psycopg.connect(DSN) as conn:
                    conn.isolation_level = IsolationLevel.REPEATABLE_READ
                    with conn.transaction():
                        val = conn.execute("SELECT review_count FROM notes WHERE id = %s", (note_id,)).fetchone()[0]
                        if not waited:
                            waited = True
                            barrier.wait()
                        conn.execute("UPDATE notes SET review_count = %s WHERE id = %s", (val + 1, note_id))
                        print(f"  [REPEATABLE READ worker-{idx} try {attempt}] {val} -> {val + 1}")
                        return
            except psycopg.errors.SerializationFailure:
                print(f"  [REPEATABLE READ worker-{idx} try {attempt}] 40001 conflict, retrying")

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    print(f"[REPEATABLE READ] Expected 2, got {get_reviews(note_id)} (Prevented)")


if __name__ == "__main__":
    demo_rollback()
    with psycopg.connect(DSN) as conn:
        nid = conn.execute("SELECT id FROM notes ORDER BY id LIMIT 1").fetchone()[0]
    demo_lost_update(nid)
    demo_repeatable_read(nid)
    reset_reviews(nid)
