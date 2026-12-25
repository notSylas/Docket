-- The head schema of the Python package's migrations, for a library this service creates. Held equal to them by
-- agent/python/tests/unit/test_native_schema.py; regenerate from a fresh `ensure_schema` database when a migration is added.
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL, 
	CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);
CREATE TABLE chunk_recipes (
	id VARCHAR NOT NULL, 
	chunk_size INTEGER NOT NULL, 
	overlap INTEGER NOT NULL, 
	splitter VARCHAR NOT NULL, 
	parser_name VARCHAR NOT NULL, 
	parser_version VARCHAR NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE workspaces (
	id VARCHAR NOT NULL, 
	name VARCHAR NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE authorized_sources (
	id VARCHAR NOT NULL, 
	workspace_id VARCHAR NOT NULL, 
	scope_path VARCHAR NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
);
CREATE INDEX ix_authorized_sources_workspace_id ON authorized_sources (workspace_id);
CREATE TABLE sources (
	id VARCHAR NOT NULL, 
	workspace_id VARCHAR NOT NULL, 
	authorized_source_id VARCHAR NOT NULL, 
	source_type VARCHAR NOT NULL, 
	path VARCHAR NOT NULL, 
	status VARCHAR(19) NOT NULL, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, sync_paused_at DATETIME, retention_deadline DATETIME, status_reason VARCHAR, display_name VARCHAR, rules_json TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(authorized_source_id) REFERENCES authorized_sources (id), 
	FOREIGN KEY(workspace_id) REFERENCES workspaces (id)
);
CREATE INDEX ix_sources_authorized_source_id ON sources (authorized_source_id);
CREATE INDEX ix_sources_workspace_id ON sources (workspace_id);
CREATE TABLE evidence_versions (
	id VARCHAR NOT NULL, 
	source_id VARCHAR NOT NULL, 
	content_hash VARCHAR NOT NULL, 
	byte_size INTEGER NOT NULL, 
	mime_type VARCHAR, 
	observed_at DATETIME NOT NULL, 
	parser_name VARCHAR NOT NULL, 
	parser_version VARCHAR NOT NULL, 
	file_path VARCHAR, formula_regions_json TEXT, page_images_json TEXT, formula_transcriptions_json TEXT, status VARCHAR(10) DEFAULT 'PENDING' NOT NULL, failure_reason VARCHAR, source_mtime FLOAT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(source_id) REFERENCES sources (id)
);
CREATE INDEX ix_evidence_versions_content_hash ON evidence_versions (content_hash);
CREATE INDEX ix_evidence_versions_source_id ON evidence_versions (source_id);
CREATE TABLE ingestion_jobs (
	id VARCHAR NOT NULL, 
	source_id VARCHAR NOT NULL, 
	status VARCHAR(9) NOT NULL, 
	started_at DATETIME NOT NULL, 
	finished_at DATETIME, 
	error TEXT, 
	stats_json TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(source_id) REFERENCES sources (id)
);
CREATE INDEX ix_ingestion_jobs_source_id ON ingestion_jobs (source_id);
CREATE TABLE evidence_units (
	id VARCHAR NOT NULL, 
	evidence_version_id VARCHAR NOT NULL, 
	unit_index INTEGER NOT NULL, 
	heading VARCHAR, 
	content_hash VARCHAR NOT NULL, unit_kind VARCHAR DEFAULT 'section' NOT NULL, locator_json TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(evidence_version_id) REFERENCES evidence_versions (id)
);
CREATE INDEX ix_evidence_units_evidence_version_id ON evidence_units (evidence_version_id);
CREATE TABLE chunks (
	id VARCHAR NOT NULL, 
	source_id VARCHAR NOT NULL, 
	evidence_version_id VARCHAR NOT NULL, 
	evidence_unit_id VARCHAR NOT NULL, 
	chunk_recipe_id VARCHAR NOT NULL, 
	ordinal INTEGER NOT NULL, 
	heading VARCHAR, 
	text TEXT NOT NULL, 
	content_hash VARCHAR NOT NULL, page_start INTEGER, page_end INTEGER, provenance VARCHAR DEFAULT 'extracted' NOT NULL, provisional BOOLEAN DEFAULT '0' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(chunk_recipe_id) REFERENCES chunk_recipes (id), 
	FOREIGN KEY(evidence_unit_id) REFERENCES evidence_units (id), 
	FOREIGN KEY(evidence_version_id) REFERENCES evidence_versions (id), 
	FOREIGN KEY(source_id) REFERENCES sources (id)
);
CREATE INDEX ix_chunks_chunk_recipe_id ON chunks (chunk_recipe_id);
CREATE INDEX ix_chunks_content_hash ON chunks (content_hash);
CREATE INDEX ix_chunks_evidence_unit_id ON chunks (evidence_unit_id);
CREATE INDEX ix_chunks_evidence_version_id ON chunks (evidence_version_id);
CREATE INDEX ix_chunks_source_id ON chunks (source_id);
CREATE INDEX ix_chunks_source_id_content_hash ON chunks (source_id, content_hash);
CREATE TABLE evidence_blob_references (
	id VARCHAR NOT NULL, 
	content_hash VARCHAR NOT NULL, 
	referencing_table VARCHAR NOT NULL, 
	referencing_id VARCHAR NOT NULL, 
	role VARCHAR NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_evidence_blob_references_tuple UNIQUE (content_hash, referencing_table, referencing_id, role)
);
CREATE INDEX ix_evidence_blob_references_content_hash ON evidence_blob_references (content_hash);
CREATE INDEX ix_evidence_blob_references_referencing ON evidence_blob_references (referencing_table, referencing_id);
CREATE VIRTUAL TABLE fts_chunks USING fts5(chunk_id UNINDEXED, text, evidence_version_id UNINDEXED, source_id UNINDEXED, tokenize='porter unicode61 remove_diacritics 2');
CREATE TABLE ingestion_file_results (
	id VARCHAR NOT NULL, 
	job_id VARCHAR NOT NULL, 
	path TEXT NOT NULL, 
	outcome VARCHAR NOT NULL, 
	chunks_written INTEGER NOT NULL, 
	failure_reason TEXT, 
	started_at DATETIME, 
	finished_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ingestion_file_job_path UNIQUE (job_id, path), 
	FOREIGN KEY(job_id) REFERENCES ingestion_jobs (id) ON DELETE CASCADE
);
CREATE INDEX ix_ingestion_file_results_job_id ON ingestion_file_results (job_id);
CREATE TABLE connector_accounts (
	id VARCHAR NOT NULL, 
	provider VARCHAR NOT NULL, 
	account_label VARCHAR NOT NULL, 
	source_id VARCHAR, 
	config_json TEXT NOT NULL, 
	cursor_json TEXT, 
	credential_ref VARCHAR, 
	last_sync_at DATETIME, 
	consent_at DATETIME NOT NULL, 
	status VARCHAR NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_connector_provider_label UNIQUE (provider, account_label), 
	FOREIGN KEY(source_id) REFERENCES sources (id)
);
CREATE INDEX ix_connector_accounts_source_id ON connector_accounts (source_id);
CREATE TABLE fts_chunk_map (chunk_id TEXT PRIMARY KEY, fts_rowid INTEGER NOT NULL, source_id TEXT, evidence_version_id TEXT);
CREATE INDEX ix_fts_chunk_map_source ON fts_chunk_map(source_id);
CREATE INDEX ix_fts_chunk_map_version ON fts_chunk_map(evidence_version_id);
CREATE INDEX ix_fts_chunk_map_rowid ON fts_chunk_map(fts_rowid);
CREATE TABLE documents (id INTEGER PRIMARY KEY AUTOINCREMENT, evidence_version_id TEXT NOT NULL UNIQUE REFERENCES evidence_versions(id) ON DELETE CASCADE, source_id TEXT NOT NULL, file_name TEXT, doc_type TEXT NOT NULL DEFAULT 'other', title TEXT, parties_json TEXT, dates_json TEXT, page_count INTEGER, family_key TEXT, source_mtime FLOAT, doc_text TEXT NOT NULL DEFAULT '', summary TEXT, supersedes_document_id INTEGER, supersedes_kind TEXT, extractor_version TEXT NOT NULL DEFAULT '1');
CREATE INDEX ix_documents_source_id ON documents(source_id);
CREATE INDEX ix_documents_family_key ON documents(family_key);
CREATE TABLE document_fields (id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE, field TEXT NOT NULL, value TEXT, normalized TEXT, evidence_chunk_id TEXT, char_span TEXT, confidence FLOAT NOT NULL DEFAULT 0, extractor_version TEXT NOT NULL DEFAULT '1');
CREATE INDEX ix_document_fields_document_id ON document_fields(document_id);
CREATE VIRTUAL TABLE fts_documents USING fts5(doc_text, meta, tokenize='porter unicode61 remove_diacritics 2');
CREATE TRIGGER documents_fts_ai AFTER INSERT ON documents BEGIN INSERT INTO fts_documents(rowid, doc_text, meta) VALUES (new.id, new.doc_text, coalesce(new.file_name,'') || ' ' || coalesce(new.title,'') || ' ' || coalesce(new.parties_json,'')); END;
CREATE TRIGGER documents_fts_ad AFTER DELETE ON documents BEGIN DELETE FROM fts_documents WHERE rowid = old.id; END;
CREATE TRIGGER documents_fts_au AFTER UPDATE ON documents BEGIN DELETE FROM fts_documents WHERE rowid = old.id; INSERT INTO fts_documents(rowid, doc_text, meta) VALUES (new.id, new.doc_text, coalesce(new.file_name,'') || ' ' || coalesce(new.title,'') || ' ' || coalesce(new.parties_json,'')); END;
CREATE TABLE chunk_aliases (
	old_chunk_id VARCHAR NOT NULL, 
	new_chunk_id VARCHAR, 
	evidence_version_id VARCHAR NOT NULL, 
	overlap FLOAT DEFAULT '0' NOT NULL, 
	PRIMARY KEY (old_chunk_id)
);
CREATE INDEX ix_chunk_aliases_evidence_version_id ON chunk_aliases (evidence_version_id);
CREATE TABLE ingest_queue (
	id VARCHAR NOT NULL, 
	source_id VARCHAR NOT NULL, 
	file_path TEXT NOT NULL, 
	tier INTEGER NOT NULL, 
	state VARCHAR DEFAULT 'queued' NOT NULL, 
	prio_class INTEGER DEFAULT '2' NOT NULL, 
	mtime FLOAT DEFAULT '0' NOT NULL, 
	recency_day INTEGER DEFAULT '0' NOT NULL, 
	byte_size INTEGER DEFAULT '0' NOT NULL, 
	attempts INTEGER DEFAULT '0' NOT NULL, 
	last_error TEXT, 
	not_before FLOAT DEFAULT '0' NOT NULL, 
	enqueued_at FLOAT DEFAULT '0' NOT NULL, 
	started_at FLOAT, 
	finished_at FLOAT, 
	duration_s FLOAT, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_ingest_queue_item UNIQUE (source_id, file_path, tier), 
	FOREIGN KEY(source_id) REFERENCES sources (id)
);
CREATE INDEX ix_ingest_queue_source_id ON ingest_queue (source_id);
CREATE INDEX ix_ingest_queue_claim ON ingest_queue (tier, state, prio_class, recency_day DESC, byte_size, mtime DESC, id);
CREATE TABLE kag_entities (id INTEGER PRIMARY KEY AUTOINCREMENT, norm TEXT NOT NULL UNIQUE, display TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'party');
CREATE TABLE kag_entity_variants (entity_id INTEGER NOT NULL REFERENCES kag_entities(id) ON DELETE CASCADE, variant TEXT NOT NULL, PRIMARY KEY (entity_id, variant));
CREATE INDEX ix_kag_entity_variants_variant ON kag_entity_variants(variant);
CREATE TABLE kag_document_entities (document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE, entity_id INTEGER NOT NULL REFERENCES kag_entities(id) ON DELETE CASCADE, role TEXT NOT NULL DEFAULT 'party', chunk_id TEXT, span_start INTEGER, span_end INTEGER, evidence_kind VARCHAR, PRIMARY KEY (document_id, entity_id, role));
CREATE INDEX ix_kag_document_entities_entity ON kag_document_entities(entity_id);
CREATE TABLE kag_document_clauses (id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE, clause_type TEXT NOT NULL, chunk_id TEXT NOT NULL, confidence FLOAT NOT NULL DEFAULT 0.6, span_start INTEGER, span_end INTEGER, evidence_kind VARCHAR);
CREATE INDEX ix_kag_document_clauses_doc_type ON kag_document_clauses(document_id, clause_type);
INSERT INTO alembic_version (version_num) VALUES ('f6c9e3a18f47');
