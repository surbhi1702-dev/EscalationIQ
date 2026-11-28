-- EscalationIQ schema. All timestamps are UTC (timestamptz).
-- Shared contract: ReleaseGuard reads eiq.issues, eiq.status_changes, eiq.releases,
-- eiq.issue_versions and eiq.escalations. Change columns here only with a note in docs/data_contract.md.
DROP SCHEMA IF EXISTS eiq CASCADE;
CREATE SCHEMA eiq;

CREATE TABLE eiq.settings (snapshot_date date NOT NULL);

CREATE TABLE eiq.issues (
    issue_key           text PRIMARY KEY,
    project             text NOT NULL,          -- Jira project key, e.g. HBASE
    module              text NOT NULL,          -- display name, e.g. HBase
    component           text NOT NULL,          -- 'Unspecified' when unknown
    issue_type          text NOT NULL,
    summary             text,
    priority_raw        text,                   -- priority label as it is now in Jira
    priority_initial    text,                   -- label at triage, before any re-prioritisation
    severity_norm       text NOT NULL,          -- S1 Blocker .. S5 Trivial
    severity_initial    text NOT NULL,
    severity_rank       smallint,               -- 1 = most severe
    is_critical         boolean NOT NULL,       -- S1 or S2
    status              text NOT NULL,
    status_category     text NOT NULL,          -- To Do / In Progress / Done
    resolution          text,
    resolution_category text NOT NULL,          -- Fixed / Duplicate / Not a defect / Won't fix / Other / Unresolved
    is_resolved         boolean NOT NULL,
    is_fixed            boolean NOT NULL,
    is_duplicate        boolean NOT NULL,
    possible_duplicate  boolean NOT NULL,
    created_at          timestamptz NOT NULL,
    resolved_at         timestamptz,
    updated_at          timestamptz,
    ttr_days            double precision,       -- created -> resolved, fixed defects only
    reopen_count        integer NOT NULL,
    is_reopened         boolean NOT NULL,
    affects_version     text,
    fix_version         text,                   -- earliest-released fix version
    fix_version_id      bigint,
    fix_release_date    timestamptz,
    fix_version_count   integer NOT NULL,
    found_in_field      boolean,                -- true = reported against an already-shipped version; null = unknown
    votes               integer NOT NULL,
    watchers            integer NOT NULL,
    assignee            text,
    reporter            text,
    desc_len            integer,
    has_stack_trace     boolean,
    has_patch_attached  boolean
);
CREATE INDEX ON eiq.issues (module, created_at);

CREATE TABLE eiq.status_changes (
    issue_key        text NOT NULL REFERENCES eiq.issues,
    seq              integer NOT NULL,          -- 1 = synthetic 'created -> Open' row
    changed_at       timestamptz NOT NULL,
    next_changed_at  timestamptz,               -- null = still in to_status at snapshot
    from_status      text,
    to_status        text NOT NULL,
    is_synthetic     boolean NOT NULL,
    is_reopen        boolean NOT NULL,          -- Resolved/Closed -> anything open
    PRIMARY KEY (issue_key, seq)
);

CREATE TABLE eiq.releases (
    project             text NOT NULL,
    module              text NOT NULL,
    version_name        text NOT NULL,
    version_id          bigint,                 -- source row id when the date came from Jira
    release_date        timestamptz,            -- calendar date of the release (00:00 UTC)
    released            boolean NOT NULL,
    release_date_source text NOT NULL,          -- jira / train / estimated / unknown (see clean.build_releases)
    PRIMARY KEY (project, version_name)
);

CREATE TABLE eiq.issue_versions (
    issue_key    text NOT NULL REFERENCES eiq.issues,
    project      text NOT NULL,
    version_name text NOT NULL,
    version_id   bigint,
    kind         text NOT NULL CHECK (kind IN ('fix', 'affects')),
    FOREIGN KEY (project, version_name) REFERENCES eiq.releases
);

CREATE TABLE eiq.customers (          -- SIMULATED
    customer_id   text PRIMARY KEY,
    customer_name text,
    customer_tier text,
    region        text
);

CREATE TABLE eiq.escalations (        -- SIMULATED tickets linked to REAL issue keys
    escalation_id  text PRIMARY KEY,
    issue_key      text NOT NULL REFERENCES eiq.issues,
    module         text NOT NULL,
    customer_id    text REFERENCES eiq.customers,
    customer_tier  text,
    region         text,
    channel        text,
    severity_label text,                  -- as typed by the support agent
    severity_norm  text,
    opened_at      timestamptz NOT NULL,
    closed_at      timestamptz,
    is_open        boolean NOT NULL,
    hours_to_close double precision,
    is_simulated   boolean NOT NULL DEFAULT true
);

-- Filled by root_cause.py and risk_model.py
CREATE TABLE eiq.root_cause_themes (
    theme_id     integer PRIMARY KEY,
    theme_label  text NOT NULL,
    top_terms    text NOT NULL,
    n_defects    integer NOT NULL
);
CREATE TABLE eiq.issue_themes (
    issue_key text PRIMARY KEY REFERENCES eiq.issues,
    theme_id  integer NOT NULL REFERENCES eiq.root_cause_themes
);
CREATE TABLE eiq.risk_scores (
    issue_key      text PRIMARY KEY REFERENCES eiq.issues,
    risk_prob      double precision NOT NULL,   -- P(slow fix > 30 days or reopened)
    risk_score     double precision NOT NULL,   -- 0..100, prob x severity weight, scaled
    risk_tier      text NOT NULL,
    top_reasons    text
);
