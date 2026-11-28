"""Sandbox data source: the Ortu et al. Jira Social Repository (real Apache Jira data).

issues.apache.org could not be reached from the build environment, so this module
reads the published PostgreSQL dump of the Apache Jira instance instead
(github.com/marcoortu/jira-social-repository, PROMISE'15 / MSR data showcase).
It writes the same raw CSV layout as fetch_jira_api.py, so everything downstream
is identical whichever source you use.

Steps:
  1. Stream the 4.5 GB dump and turn the INSERT statements of the 5 tables we need
     into CSV files (45 s, pure Python, no full restore needed).
  2. COPY them into a 'raw' schema in PostgreSQL.
  3. Export the chosen projects to data/raw/*.csv.gz in the common raw layout.

Usage:
  python -m escalationiq.extract_dump --dump /path/emotion_dataset_jira.sql --workdir /tmp/eiq
"""
import argparse, csv, json, os, re
import psycopg2
from . import config

KEEP = {"jira_issue_report", "jira_issue_changelog_item", "jira_issue_fixversion",
        "jira_issue_affectedversion", "jira_version"}
HEAD = re.compile(r"^INSERT INTO (\w+) \(([^)]*)\) VALUES \(")

RAW_DDL = """
CREATE SCHEMA IF NOT EXISTS raw;
DROP TABLE IF EXISTS raw.jira_issue_affectedversion, raw.jira_issue_changelog_item,
  raw.jira_issue_fixversion, raw.jira_issue_report, raw.jira_version;
CREATE TABLE raw.jira_issue_affectedversion (issue_id integer NOT NULL, affected_version_id bigint NOT NULL);
CREATE TABLE raw.jira_issue_changelog_item (id integer NOT NULL, date timestamp, field_name text,
  new_value text, original_value text, author_id integer, issue_report_id integer);
CREATE TABLE raw.jira_issue_fixversion (issue_id integer NOT NULL, fix_version_id bigint NOT NULL);
CREATE TABLE raw.jira_issue_report (id integer NOT NULL, created timestamp, description text,
  key varchar(255), priority text, project varchar(255), project_name varchar(255),
  repositoryname varchar(255), resolution text, resolved timestamp, status varchar(255), title text,
  type text, updated timestamp, votes integer, watchers integer, assignee_id integer, reporter_id integer);
CREATE TABLE raw.jira_version (id bigint NOT NULL, is_archived boolean, description text, name text,
  project_name text, release_date timestamp, is_released boolean, uri text);
"""


def _statements(path):
    """Yield complete INSERT statements (they can span lines inside quoted text)."""
    buf, quotes = [], 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not buf and not line.startswith("INSERT INTO"):
                continue
            buf.append(line)
            quotes += line.count("'")
            if quotes % 2 == 0 and line.rstrip().endswith(");"):
                yield "".join(buf)
                buf, quotes = [], 0


def _parse_values(s, i):
    """Parse a pg_dump VALUES (...) tuple. Strings use '' for a quote (standard_conforming_strings)."""
    vals, n = [], len(s)
    while True:
        while s[i] == " ":
            i += 1
        if s[i] == "'":
            j, parts = i + 1, []
            while True:
                k = s.index("'", j)
                parts.append(s[j:k])
                if k + 1 < n and s[k + 1] == "'":
                    parts.append("'"); j = k + 2
                else:
                    i = k + 1; break
            vals.append("".join(parts))
        else:
            k = i
            while s[k] not in ",)":
                k += 1
            tok = s[i:k].strip()
            vals.append(None if tok == "NULL" else tok)
            i = k
        while s[i] == " ":
            i += 1
        if s[i] == ",":
            i += 1; continue
        if s[i] == ")":
            return vals
        raise ValueError(f"unexpected {s[i]!r} at {i}")


def dump_to_csv(dump_path, outdir):
    os.makedirs(outdir, exist_ok=True)
    files, writers, counts = {}, {}, {}
    for st in _statements(dump_path):
        m = HEAD.match(st)
        if not m or m.group(1) not in KEEP:
            continue
        t = m.group(1)
        if t not in writers:
            files[t] = open(os.path.join(outdir, t + ".csv"), "w", newline="", encoding="utf-8")
            writers[t] = csv.writer(files[t])
            writers[t].writerow([c.strip() for c in m.group(2).split(",")])
        writers[t].writerow(["\\N" if v is None else v for v in _parse_values(st, m.end())])
        counts[t] = counts.get(t, 0) + 1
    for f in files.values():
        f.close()
    return counts


def load_raw_schema(csvdir, conn):
    with conn.cursor() as cur:
        cur.execute(RAW_DDL)
        for t in sorted(KEEP):
            with open(os.path.join(csvdir, t + ".csv"), encoding="utf-8") as f:
                cur.copy_expert(f"COPY raw.{t} FROM STDIN WITH (FORMAT csv, HEADER true, NULL '\\N')", f)
        cur.execute("""
            CREATE INDEX ON raw.jira_issue_changelog_item(issue_report_id);
            CREATE INDEX ON raw.jira_issue_fixversion(issue_id);
            CREATE INDEX ON raw.jira_issue_affectedversion(issue_id);
            CREATE INDEX ON raw.jira_issue_report(project);
            ANALYZE;""")
    conn.commit()


EXPORTS = {
    # Common raw layout, shared with fetch_jira_api.py. Timestamps stay as the source wrote them.
    "issues": """
        SELECT r.key AS issue_key, r.project, r.type AS issue_type, r.priority, r.status, r.resolution,
               r.created, r.resolved, r.updated, r.title AS summary, r.description, r.votes, r.watchers,
               r.assignee_id::text AS assignee, r.reporter_id::text AS reporter, NULL::text AS components
        FROM raw.jira_issue_report r
        WHERE r.repositoryname = 'ASF' AND r.project = ANY(%(p)s)""",
    "changelog": """
        SELECT r.key AS issue_key, c.date AS changed_at, c.field_name AS field,
               c.original_value AS from_value, c.new_value AS to_value
        FROM raw.jira_issue_changelog_item c JOIN raw.jira_issue_report r ON r.id = c.issue_report_id
        WHERE r.repositoryname = 'ASF' AND r.project = ANY(%(p)s)
          AND c.field_name IN ('status','resolution','priority','Component','Fix Version','Version','issuetype')""",
    "issue_versions": """
        SELECT r.key AS issue_key, f.fix_version_id AS version_id, v.name AS version_name, 'fix' AS kind
        FROM raw.jira_issue_fixversion f JOIN raw.jira_issue_report r ON r.id = f.issue_id
        LEFT JOIN raw.jira_version v ON v.id = f.fix_version_id
        WHERE r.repositoryname = 'ASF' AND r.project = ANY(%(p)s)
        UNION ALL
        SELECT r.key, a.affected_version_id, v.name, 'affects'
        FROM raw.jira_issue_affectedversion a JOIN raw.jira_issue_report r ON r.id = a.issue_id
        LEFT JOIN raw.jira_version v ON v.id = a.affected_version_id
        WHERE r.repositoryname = 'ASF' AND r.project = ANY(%(p)s)""",
    # NOTE: the dump keeps ONE version row per version *name* across all Jira instances, so a
    # Hive "0.10.0" link can point at a JBoss row with a JBoss release date. We export every row
    # with its owning project so clean.py can decide which release dates to trust.
    "versions": """
        WITH owners AS (SELECT DISTINCT project, project_name FROM raw.jira_issue_report
                        WHERE repositoryname = 'ASF' AND project = ANY(%(p)s))
        SELECT o.project, v.project_name, v.id AS version_id, v.name AS version_name,
               v.release_date, v.is_released AS released, v.uri
        FROM raw.jira_version v LEFT JOIN owners o ON o.project_name = v.project_name
        WHERE o.project IS NOT NULL
           OR v.id IN (SELECT fix_version_id FROM raw.jira_issue_fixversion
                       UNION SELECT affected_version_id FROM raw.jira_issue_affectedversion)""",
}


def export_raw(conn, projects=config.PROJECTS):
    import pandas as pd
    config.DATA_RAW.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, sql in EXPORTS.items():
        df = pd.read_sql(sql, conn, params={"p": projects})
        df.to_csv(config.DATA_RAW / f"{name}.csv.gz", index=False)
        out[name] = len(df)
    meta = {"source": "ortu_jira_social_repository_dump",
            "source_url": "https://github.com/marcoortu/jira-social-repository",
            "timestamps": f"naive, UTC+{config.DUMP_NAIVE_UTC_OFFSET_HOURS}",
            "projects": projects, "rows": out}
    (config.DATA_RAW / "raw_meta.json").write_text(json.dumps(meta, indent=2))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", help="path to emotion_dataset_jira.sql (skip if raw schema is loaded)")
    ap.add_argument("--workdir", default="/tmp/eiq_dump")
    a = ap.parse_args()
    conn = psycopg2.connect(config.DB_URL)
    if a.dump:
        print("parsed rows:", dump_to_csv(a.dump, a.workdir))
        load_raw_schema(a.workdir, conn)
    print("exported:", export_raw(conn))


if __name__ == "__main__":
    main()
