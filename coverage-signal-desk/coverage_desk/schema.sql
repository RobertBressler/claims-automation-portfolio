-- Coverage Signal Desk schema (SQLite >= 3.35).
--
-- Design rule: every business guarantee is a constraint, index or trigger.
-- Application code that forgets a check is a bug; a constraint that is
-- forgotten is a failed INSERT.

-- Raw inputs, content-addressed: re-ingesting an identical file is a no-op.
CREATE TABLE IF NOT EXISTS source_file (
    id            INTEGER PRIMARY KEY,
    jurisdiction  TEXT,
    kind          TEXT NOT NULL,
    filename      TEXT NOT NULL,
    sha256        TEXT NOT NULL UNIQUE,
    snapshot_date TEXT,
    ingested_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_record (
    id             INTEGER PRIMARY KEY,
    source_file_id INTEGER NOT NULL REFERENCES source_file(id),
    row_number     INTEGER NOT NULL,
    payload        TEXT NOT NULL,              -- the row exactly as published (JSON)
    UNIQUE (source_file_id, row_number)
);

-- One row per real-world business, however many records describe it.
CREATE TABLE IF NOT EXISTS canonical_business (
    id            INTEGER PRIMARY KEY,
    display_name  TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'ACTIVE'
                  CHECK (status IN ('ACTIVE', 'REVIEW_HOLD', 'CONSUMED', 'SUPPRESSED')),
    status_reason TEXT,
    phone_e164    TEXT,
    street        TEXT,
    city          TEXT,
    postal        TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- Ratchet: CONSUMED may only move to SUPPRESSED; SUPPRESSED never moves.
-- A business that has had its one initial contact can never look new again.
CREATE TRIGGER IF NOT EXISTS canonical_status_ratchet
BEFORE UPDATE OF status ON canonical_business
WHEN (OLD.status = 'SUPPRESSED' AND NEW.status <> 'SUPPRESSED')
  OR (OLD.status = 'CONSUMED'   AND NEW.status NOT IN ('CONSUMED', 'SUPPRESSED'))
BEGIN
    SELECT RAISE(ABORT, 'canonical_status_ratchet: consumed/suppressed businesses never clear');
END;

-- Identity keys. Aliases are only ever added; one alias names one business.
CREATE TABLE IF NOT EXISTS canonical_alias (
    id           INTEGER PRIMARY KEY,
    canonical_id INTEGER NOT NULL REFERENCES canonical_business(id),
    kind         TEXT NOT NULL CHECK (kind IN ('license', 'entity_id', 'fein',
                                               'phone', 'address', 'name_city', 'dba_city')),
    strength     TEXT NOT NULL CHECK (strength IN ('STRONG', 'WEAK')),
    value        TEXT NOT NULL,
    source       TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    UNIQUE (kind, value)
);
CREATE INDEX IF NOT EXISTS canonical_alias_owner ON canonical_alias(canonical_id);

CREATE TRIGGER IF NOT EXISTS canonical_alias_append_only
BEFORE DELETE ON canonical_alias
BEGIN
    SELECT RAISE(ABORT, 'canonical_alias_append_only: aliases are never deleted');
END;

-- A record that points at two different businesses is never merged.
CREATE TABLE IF NOT EXISTS identity_review (
    id                    INTEGER PRIMARY KEY,
    decision_key          TEXT NOT NULL UNIQUE,
    record_ref            TEXT NOT NULL,
    record_summary        TEXT NOT NULL,
    candidate_ids         TEXT NOT NULL,      -- JSON list of canonical ids
    reason                TEXT NOT NULL,
    status                TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'RESOLVED')),
    resolved_canonical_id INTEGER REFERENCES canonical_business(id),
    created_at            TEXT NOT NULL,
    resolved_at           TEXT
);

-- Licensing launch events. dedupe_key excludes dates so a corrected
-- re-publication updates the event instead of duplicating it.
CREATE TABLE IF NOT EXISTS regulatory_event (
    id                INTEGER PRIMARY KEY,
    dedupe_key        TEXT NOT NULL UNIQUE,
    canonical_id      INTEGER REFERENCES canonical_business(id),
    pending_review_id INTEGER REFERENCES identity_review(id),
    source_record_id  INTEGER NOT NULL REFERENCES source_record(id),
    jurisdiction      TEXT NOT NULL,
    license_type      TEXT NOT NULL,
    license_no        TEXT NOT NULL,
    trade             TEXT NOT NULL,
    freshness         TEXT NOT NULL CHECK (freshness IN ('ORIGINAL_DATE', 'DIFF_DETECTED')),
    event_date        TEXT,
    first_seen_date   TEXT,
    observed_at       TEXT NOT NULL,
    -- No fabricated official dates: a source that publishes no issue date
    -- can only ever say "first appeared in the file".
    CONSTRAINT regulatory_event_date_ck CHECK (
        (freshness = 'ORIGINAL_DATE' AND event_date IS NOT NULL AND first_seen_date IS NULL)
     OR (freshness = 'DIFF_DETECTED' AND event_date IS NULL AND first_seen_date IS NOT NULL)
    ),
    CHECK (canonical_id IS NOT NULL OR pending_review_id IS NOT NULL)
);

-- Snapshot memory for DIFF_DETECTED sources.
CREATE TABLE IF NOT EXISTS license_seen (
    jurisdiction    TEXT NOT NULL,
    license_type    TEXT NOT NULL,
    license_no      TEXT NOT NULL,
    first_seen_date TEXT NOT NULL,
    in_baseline     INTEGER NOT NULL CHECK (in_baseline IN (0, 1)),
    PRIMARY KEY (jurisdiction, license_type, license_no)
);

-- Workers' compensation proof-of-coverage and exemption filings.
CREATE TABLE IF NOT EXISTS coverage_fact (
    id                INTEGER PRIMARY KEY,
    dedupe_key        TEXT NOT NULL UNIQUE,
    canonical_id      INTEGER REFERENCES canonical_business(id),   -- NULL = no business matched
    source_record_id  INTEGER NOT NULL REFERENCES source_record(id),
    kind              TEXT NOT NULL CHECK (kind IN ('POLICY', 'EXEMPTION')),
    reference         TEXT NOT NULL,          -- policy number or exemption certificate
    carrier           TEXT,
    effective_date    TEXT NOT NULL,
    expiration_date   TEXT NOT NULL,
    cancellation_date TEXT,
    CHECK (expiration_date > effective_date),
    CHECK (cancellation_date IS NULL OR cancellation_date >= effective_date)
);
CREATE INDEX IF NOT EXISTS coverage_fact_owner ON coverage_fact(canonical_id);

-- Do-not-contact list (regulatory and customer requests). Additive only.
CREATE TABLE IF NOT EXISTS suppression (
    id       INTEGER PRIMARY KEY,
    kind     TEXT NOT NULL CHECK (kind IN ('phone', 'canonical')),
    value    TEXT NOT NULL,
    reason   TEXT NOT NULL,
    source   TEXT NOT NULL,
    added_at TEXT NOT NULL,
    UNIQUE (kind, value)
);

-- A business gets one NEW work item, ever. Unworked items carry forward.
CREATE TABLE IF NOT EXISTS work_item (
    id                INTEGER PRIMARY KEY,
    canonical_id      INTEGER NOT NULL REFERENCES canonical_business(id),
    kind              TEXT NOT NULL DEFAULT 'NEW' CHECK (kind IN ('NEW')),
    status            TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'WORKED', 'EXPIRED')),
    score             INTEGER NOT NULL,
    reasons           TEXT NOT NULL,          -- JSON: explainable score components
    coverage_status   TEXT NOT NULL,
    first_cohort_date TEXT NOT NULL,
    expires_on        TEXT NOT NULL,
    created_at        TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS work_item_one_new
    ON work_item(canonical_id) WHERE kind = 'NEW';

-- Daily cohort: built once, then frozen.
CREATE TABLE IF NOT EXISTS cohort (
    cohort_date  TEXT PRIMARY KEY,
    run_id       INTEGER,
    target       INTEGER NOT NULL,
    size         INTEGER NOT NULL DEFAULT 0,
    short_reason TEXT,
    built_at     TEXT NOT NULL,
    frozen_at    TEXT
);

CREATE TRIGGER IF NOT EXISTS cohort_never_unfreezes
BEFORE UPDATE ON cohort
WHEN OLD.frozen_at IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'cohort_never_unfreezes: a frozen cohort is immutable');
END;

CREATE TABLE IF NOT EXISTS cohort_entry (
    cohort_date  TEXT NOT NULL REFERENCES cohort(cohort_date),
    work_item_id INTEGER NOT NULL REFERENCES work_item(id),
    canonical_id INTEGER NOT NULL REFERENCES canonical_business(id),
    rank         INTEGER NOT NULL CHECK (rank >= 1),
    carried      INTEGER NOT NULL CHECK (carried IN (0, 1)),
    PRIMARY KEY (cohort_date, work_item_id),
    UNIQUE (cohort_date, canonical_id),
    UNIQUE (cohort_date, rank)
);

CREATE TRIGGER IF NOT EXISTS cohort_entry_frozen
BEFORE INSERT ON cohort_entry
WHEN (SELECT frozen_at FROM cohort WHERE cohort_date = NEW.cohort_date) IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'cohort_entry_frozen: cannot add to a frozen cohort');
END;

CREATE TRIGGER IF NOT EXISTS cohort_entry_hard_max
BEFORE INSERT ON cohort_entry
WHEN (SELECT count(*) FROM cohort_entry WHERE cohort_date = NEW.cohort_date) >= 20
BEGIN
    SELECT RAISE(ABORT, 'cohort_entry_hard_max: a cohort never exceeds 20');
END;

CREATE TRIGGER IF NOT EXISTS cohort_entry_no_delete
BEFORE DELETE ON cohort_entry
WHEN (SELECT frozen_at FROM cohort WHERE cohort_date = OLD.cohort_date) IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'cohort_entry_no_delete: frozen cohorts keep their history');
END;

-- Contact attempts. THE guarantee: one initial contact per business, ever.
CREATE TABLE IF NOT EXISTS contact_attempt (
    id           INTEGER PRIMARY KEY,
    canonical_id INTEGER NOT NULL REFERENCES canonical_business(id),
    work_item_id INTEGER NOT NULL REFERENCES work_item(id),
    cohort_date  TEXT NOT NULL,
    attempt_type TEXT NOT NULL DEFAULT 'INITIAL' CHECK (attempt_type IN ('INITIAL')),
    phone_e164   TEXT NOT NULL,
    claimed_by   TEXT NOT NULL,
    claimed_at   TEXT NOT NULL,
    outcome      TEXT CHECK (outcome IN ('QUOTE_REQUESTED', 'COVERAGE_CONFIRMED', 'NOT_INTERESTED',
                                         'VOICEMAIL', 'WRONG_NUMBER', 'DO_NOT_CONTACT')),
    notes        TEXT,
    completed_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS contact_attempt_one_initial
    ON contact_attempt(canonical_id) WHERE attempt_type = 'INITIAL';

CREATE TRIGGER IF NOT EXISTS contact_attempt_callable
BEFORE INSERT ON contact_attempt
WHEN (SELECT status FROM canonical_business WHERE id = NEW.canonical_id) <> 'ACTIVE'
BEGIN
    SELECT RAISE(ABORT, 'contact_attempt_callable: business is not callable');
END;

-- Claiming the attempt consumes the business in the same statement.
CREATE TRIGGER IF NOT EXISTS contact_attempt_consumes
AFTER INSERT ON contact_attempt
BEGIN
    UPDATE canonical_business
       SET status = 'CONSUMED', status_reason = 'initial contact claimed', updated_at = NEW.claimed_at
     WHERE id = NEW.canonical_id;
    UPDATE work_item SET status = 'WORKED' WHERE id = NEW.work_item_id;
END;

CREATE TRIGGER IF NOT EXISTS contact_attempt_outcome_once
BEFORE UPDATE OF outcome ON contact_attempt
WHEN OLD.outcome IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'contact_attempt_outcome_once: outcomes are recorded once');
END;

-- Transactional outbox toward the CRM (the CRM stays the system of record
-- for the relationship; this database is authoritative for outreach rules).
CREATE TABLE IF NOT EXISTS crm_outbox (
    id              INTEGER PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    kind            TEXT NOT NULL,
    payload         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'SENT', 'DEAD')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    last_error      TEXT,
    created_at      TEXT NOT NULL,
    sent_at         TEXT
);

-- Run ledger: one running job per kind; every run leaves a record.
CREATE TABLE IF NOT EXISTS pipeline_run (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    ok          INTEGER,
    stats       TEXT,
    error       TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS pipeline_run_one_running
    ON pipeline_run(kind) WHERE finished_at IS NULL;
