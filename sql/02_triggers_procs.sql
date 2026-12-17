CREATE OR REPLACE FUNCTION fn_log_review_state()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.review_state IS DISTINCT FROM OLD.review_state THEN
        INSERT INTO review_log (note_id, old_state, new_state)
        VALUES (NEW.id, OLD.review_state, NEW.review_state);
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_notes_review_state
AFTER UPDATE OF review_state ON notes
FOR EACH ROW
EXECUTE FUNCTION fn_log_review_state();

CREATE OR REPLACE PROCEDURE set_note_state(
    p_note_id INT,
    p_new_state TEXT
)
LANGUAGE plpgsql
AS $$
DECLARE
    v_old TEXT;
BEGIN
    IF p_new_state NOT IN ('unreviewed', 'in_progress', 'mastered') THEN
        RAISE EXCEPTION 'Invalid review_state: %', p_new_state USING ERRCODE = '22023';
    END IF;

    SELECT review_state INTO v_old FROM notes WHERE id = p_note_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Note % not found', p_note_id USING ERRCODE = 'P0002';
    END IF;

    IF v_old = p_new_state THEN
        RAISE EXCEPTION 'Note % already in state %', p_note_id, p_new_state USING ERRCODE = '22023';
    END IF;

    UPDATE notes
    SET review_state = p_new_state,
        review_count = review_count + 1,
        updated_at = now()
    WHERE id = p_note_id;
END;
$$;

GRANT EXECUTE ON PROCEDURE set_note_state(INT, TEXT) TO obsidian_app;
