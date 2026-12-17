// Поиск заметок-сирот без связей
MATCH (n:Note)
WHERE NOT (n)-[:LINKS_TO]-()
RETURN n.title, n.rel_path
ORDER BY n.rel_path;

// Поиск самых востребованных несуществующих заметок
MATCH (n:Note)-[:BROKEN_LINK]->(m:MissingNote)
RETURN m.title AS missing_title, count(DISTINCT n) AS mentions
ORDER BY mentions DESC;

// Двухшаговая окрестность вокруг главной заметки-хаба
MATCH (hub:Note)
WITH hub, count { (hub)<-[:LINKS_TO]-() } AS deg
ORDER BY deg DESC LIMIT 1
MATCH (hub)-[r:LINKS_TO*1..2]-(neighbor:Note)
UNWIND r AS rel
RETURN DISTINCT startNode(rel).title AS source, endNode(rel).title AS target;

// Кратчайший путь между заметками из разных папок (от 2 переходов)
MATCH (a:Note)-[:IN_FOLDER]->(fa:Folder), (b:Note)-[:IN_FOLDER]->(fb:Folder)
WHERE fa.path <> fb.path
MATCH p = shortestPath((a)-[:LINKS_TO*1..6]->(b))
WHERE length(p) >= 2
RETURN length(p) AS depth, [node IN nodes(p) | node.title] AS path
ORDER BY depth DESC LIMIT 5;

// Рекомендация новых ссылок для хаба по общим соседям
MATCH (a:Note)
WITH a, count { (a)-[:LINKS_TO]-() } AS deg
ORDER BY deg DESC LIMIT 1
MATCH (a)-[:LINKS_TO]-(common:Note)-[:LINKS_TO]-(b:Note)
WHERE a <> b AND NOT (a)-[:LINKS_TO]-(b)
RETURN a.title AS source_note, b.title AS candidate, count(DISTINCT common) AS shared_links
ORDER BY shared_links DESC, candidate LIMIT 5;

// Поиск направленных циклов в графе заметок
MATCH p = (n:Note)-[:LINKS_TO*2..4]->(n)
RETURN [node IN nodes(p) | node.title] AS cycle
LIMIT 5;

// Полнотекстовый поиск по индексу note_fulltext_idx
CALL db.index.fulltext.queryNodes('note_fulltext_idx', 'graph OR transaction')
YIELD node, score
RETURN node.title AS title, round(score, 3) AS fts_score
ORDER BY fts_score DESC LIMIT 5;
