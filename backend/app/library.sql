CREATE TABLE IF NOT EXISTS archive_queue (
 report_id INTEGER PRIMARY KEY REFERENCES report_versions, error TEXT DEFAULT '', retry_at REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS report_archive (
 report_id INTEGER PRIMARY KEY REFERENCES report_versions, body_gz BLOB NOT NULL, sha256 TEXT NOT NULL,
 useful INTEGER NOT NULL, consent INTEGER NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS report_sharing (
 report_id INTEGER PRIMARY KEY REFERENCES report_versions, enabled INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS case_documents (
 id INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, report_id INTEGER NOT NULL REFERENCES report_archive,
 shared INTEGER NOT NULL, summary TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX IF NOT EXISTS case_current ON case_documents(report_id,shared) WHERE active=1;
CREATE TABLE IF NOT EXISTS library_scope (
 order_id INTEGER NOT NULL, revision INTEGER NOT NULL, case_ids TEXT NOT NULL, PRIMARY KEY(order_id,revision));
CREATE TABLE IF NOT EXISTS library_searches (
 task_id INTEGER NOT NULL, attempt INTEGER NOT NULL, order_id INTEGER NOT NULL, revision INTEGER NOT NULL,
 stage TEXT NOT NULL, hits TEXT NOT NULL, citations TEXT NOT NULL DEFAULT '[]', created_at REAL NOT NULL,
 PRIMARY KEY(task_id,attempt));
CREATE INDEX IF NOT EXISTS library_search_order ON library_searches(order_id,revision);
CREATE TABLE IF NOT EXISTS github_sources (
 repo TEXT PRIMARY KEY, topic TEXT NOT NULL, description TEXT NOT NULL, license TEXT NOT NULL,
 updated_at TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0, head TEXT, ref TEXT, kind TEXT);
CREATE TABLE IF NOT EXISTS snapshot_facts (
 snapshot_id INTEGER PRIMARY KEY REFERENCES knowledge_snapshots, topic TEXT NOT NULL, kind TEXT NOT NULL, facts TEXT NOT NULL);
INSERT OR IGNORE INTO github_sources(repo,topic,description,license,updated_at,approved)
 VALUES('pallets/flask','Web 框架','原项目采集白名单中的 Python Web 框架','BSD-3-Clause','',1);
CREATE TABLE IF NOT EXISTS github_schedule (
 id INTEGER PRIMARY KEY CHECK(id=1), due REAL NOT NULL DEFAULT 0, owner TEXT, expires REAL NOT NULL DEFAULT 0);
INSERT OR IGNORE INTO github_schedule(id) VALUES(1);
CREATE TABLE IF NOT EXISTS github_runs (
 id INTEGER PRIMARY KEY, started REAL NOT NULL, finished REAL, status TEXT NOT NULL, results TEXT NOT NULL DEFAULT '[]');

