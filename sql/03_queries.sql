-- Неявное соединение трёх таблиц через WHERE: заметки с тегами sql или graph
SELECT n.id, n.title, t.name AS tag_name
FROM notes n, note_tags nt, tags t
WHERE n.id = nt.note_id
  AND nt.tag_id = t.id
  AND t.name IN ('sql', 'graph')
ORDER BY n.title;

-- Вложенный SELECT: заметки длиннее среднего объёма по своей папке
SELECT n.title, f.path AS folder_path, n.word_count
FROM notes n
JOIN folders f ON f.id = n.folder_id
WHERE n.word_count > (
    SELECT AVG(n2.word_count)
    FROM notes n2
    WHERE n2.folder_id = n.folder_id
)
ORDER BY n.word_count DESC;

-- Запрос с WITH: сводка по папкам (заметки, целые и битые ссылки)
WITH folder_stats AS (
    SELECT
        f.path AS folder_path,
        COUNT(DISTINCT n.id) AS notes_count,
        COUNT(l.id) FILTER (WHERE l.target_note_id IS NOT NULL) AS resolved_links,
        COUNT(l.id) FILTER (WHERE l.target_note_id IS NULL) AS broken_links
    FROM folders f
    LEFT JOIN notes n ON n.folder_id = f.id
    LEFT JOIN links l ON l.source_note_id = n.id
    GROUP BY f.path
)
SELECT * FROM folder_stats ORDER BY notes_count DESC;

-- Явный JOIN: ссылки между заметками из разных папок
SELECT src.title AS from_note, sf.path AS from_folder, tgt.title AS to_note, tf.path AS to_folder
FROM links l
JOIN notes src ON src.id = l.source_note_id
JOIN notes tgt ON tgt.id = l.target_note_id
JOIN folders sf ON sf.id = src.folder_id
JOIN folders tf ON tf.id = tgt.folder_id
WHERE sf.id <> tf.id
ORDER BY sf.path, src.title;

-- LEFT JOIN: заметки-сироты без входящих и исходящих ссылок
SELECT n.id, n.title, n.rel_path
FROM notes n
LEFT JOIN links l_out ON l_out.source_note_id = n.id
LEFT JOIN links l_in ON l_in.target_note_id = n.id
WHERE l_out.id IS NULL AND l_in.id IS NULL
ORDER BY n.rel_path;

-- GROUP BY и ORDER BY: число заметок и суммарный объём по папкам
SELECT coalesce(f.path, '/') AS folder_path, COUNT(*) AS notes_count, SUM(n.word_count) AS total_words
FROM notes n
LEFT JOIN folders f ON f.id = n.folder_id
GROUP BY coalesce(f.path, '/')
ORDER BY notes_count DESC, total_words DESC;

-- Агрегация в результирующих полях: статистика по папкам и список тегов
SELECT
    f.path AS folder_path,
    COUNT(DISTINCT n.id) AS notes_count,
    ROUND(AVG(n.word_count), 1) AS avg_words,
    STRING_AGG(DISTINCT t.name, ', ' ORDER BY t.name) AS tags_list
FROM folders f
LEFT JOIN notes n ON n.folder_id = f.id
LEFT JOIN note_tags nt ON nt.note_id = n.id
LEFT JOIN tags t ON t.id = nt.tag_id
GROUP BY f.path
ORDER BY notes_count DESC;

-- Агрегация в подзапросе внутри WHERE: заметки длиннее среднего по всему хранилищу
SELECT title, word_count
FROM notes
WHERE word_count > (SELECT AVG(word_count) FROM notes)
ORDER BY word_count DESC;

-- HAVING: несуществующие заметки, на которые ссылаются минимум из двух заметок
SELECT raw_target AS missing_title, COUNT(DISTINCT source_note_id) AS mentions
FROM links
WHERE target_note_id IS NULL
GROUP BY raw_target
HAVING COUNT(DISTINCT source_note_id) >= 2
ORDER BY mentions DESC;

-- Оконная функция: рейтинг хабов внутри папок и накопительный объём по датам
WITH deg AS (
    SELECT n.id, n.title, coalesce(f.path, '/') AS folder_path, n.word_count, n.note_date, COUNT(l.id) AS in_degree
    FROM notes n
    LEFT JOIN folders f ON f.id = n.folder_id
    LEFT JOIN links l ON l.target_note_id = n.id
    GROUP BY n.id, n.title, f.path, n.word_count, n.note_date
)
SELECT
    folder_path,
    title,
    in_degree,
    DENSE_RANK() OVER (PARTITION BY folder_path ORDER BY in_degree DESC) AS rank_in_folder,
    SUM(word_count) OVER (ORDER BY note_date NULLS LAST, id) AS cumulative_words
FROM deg
ORDER BY folder_path, rank_in_folder;

-- Вызов хранимой процедуры и проверка триггера review_log (с откатом)
BEGIN;
CALL set_note_state(1, 'in_progress');
SELECT note_id, old_state, new_state FROM review_log ORDER BY id DESC LIMIT 3;
ROLLBACK;

-- Выход за рамки курса: рекурсивный поиск путей (WITH RECURSIVE) и нечёткий поиск (pg_trgm)
WITH RECURSIVE link_path AS (
    SELECT id AS root_id, folder_id AS root_folder, id AS current_id, ARRAY[id] AS path_ids, ARRAY[title] AS titles, 0 AS depth
    FROM notes
    UNION ALL
    SELECT lp.root_id, lp.root_folder, l.target_note_id, lp.path_ids || l.target_note_id, lp.titles || tgt.title, lp.depth + 1
    FROM link_path lp
    JOIN links l ON l.source_note_id = lp.current_id
    JOIN notes tgt ON tgt.id = l.target_note_id
    WHERE l.target_note_id IS NOT NULL
      AND NOT (l.target_note_id = ANY(lp.path_ids))
      AND lp.depth < 4
)
SELECT lp.depth, array_to_string(lp.titles, ' -> ') AS chain
FROM link_path lp
JOIN notes dst ON dst.id = lp.current_id
WHERE lp.depth >= 3 AND dst.folder_id IS DISTINCT FROM lp.root_folder
ORDER BY lp.depth DESC
LIMIT 5;

EXPLAIN (ANALYZE, BUFFERS)
SELECT title, ROUND(similarity(title, 'Lexcal Typology')::numeric, 3) AS sim
FROM notes
WHERE similarity(title, 'Lexcal Typology') > 0.25
ORDER BY sim DESC;
