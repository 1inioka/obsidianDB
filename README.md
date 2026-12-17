# obsidianDB

Индекс и API поверх любого Markdown-хранилища Obsidian на базе **PostgreSQL 16** и **Neo4j 5**.

## Зачем это нужно

- **Поиск пробелов и наведение порядка в базе:** показывает несуществующие заметки, на которые  чаще всего ссылаются в хранилище через `[[...]]`, находит заметки-сироты без связей и предлагает недостающие ссылки по общим соседям и тегам.
- **Трекинг повторения перед экзаменами:** позволяет отмечать прогресс по заметкам (`unreviewed` -> `in_progress` -> `mastered`) и вести историю изменений в БД, не засоряя сами `.md`-файлы.
- **Быстрый доступ для скриптов и ботов:** отдаёт поиск и граф связей по HTTP, даже когда сам Obsidian закрыт.

По умолчанию используется тестовое хранилище `sample_vault/`. Своё хранилище можно подключить в режиме read-only:

```bash
VAULT_HOST_PATH=/path/to/obsidian docker compose up -d --build
```

## Запуск

```bash
docker compose up -d --build
```

- Swagger UI: `http://localhost:8000/docs`
- Healthcheck: `http://localhost:8000/health`
- Neo4j Browser: `http://localhost:7474` (`neo4j` / `obsidian_neo4j_pass`)

При необходимости исключить служебные папки можно через `IGNORE_DIRS=copilot,templates`.

## Структура

- `sync.py` — read-only парсер `.md` (папки, YAML frontmatter, inline `#tags`, `[[wikilinks]]`) и синхронизация в PostgreSQL и Neo4j.
- `api.py` — FastAPI-сервис (`/notes`, `/notes/search`, `/graph/path`, `/graph/recommendations/{title}`, `/graph/missing`).
- `sql/01_schema.sql`, `sql/02_triggers_procs.sql` — Схема (6 таблиц), индексы (`pg_trgm`), роль `obsidian_app`, триггер `review_log` и процедура `set_note_state`.
- `sql/03_queries.sql`, `sql/04_transactions.py` — запросы, `ROLLBACK` и разбор Lost Update (`READ COMMITTED` vs `REPEATABLE READ`).
- `nosql/01_constraints.cypher`, `nosql/02_queries.cypher`, `nosql/02_demo.py` — ограничения Neo4j 5, `shortestPath`, рекомендации по общим соседям, циклы и бенчмарк с PostgreSQL.

## Проверка

```bash
docker compose exec -T postgres psql -U postgres -d obsidiandb -v ON_ERROR_STOP=1 < sql/03_queries.sql
docker compose exec -T api python sql/04_transactions.py
docker compose exec -T api python nosql/02_demo.py
```
