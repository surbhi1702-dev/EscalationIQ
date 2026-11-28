# Data contract (shared with ReleaseGuard)

EscalationIQ owns the data. ReleaseGuard reads it. Columns may be added, but existing ones are
not renamed or removed without a note here.

**Location:** `data/cleaned/` in this repo. A copy is in the project's shared folder
`projects/escalationiq/data_shared/`. PostgreSQL: schema `eiq` (`sql/01_schema.sql`).
**Time:** all timestamps are UTC, written as ISO 8601 (`2013-04-02T03:20:23Z`).
**Snapshot:** 2013-12-18 (`eiq.settings`). Measure ages and "still open" against it.

| Table / file | Grain | Key | Notes |
|---|---|---|---|
| `issues.csv` / `eiq.issues` | one row per bug | `issue_key` | Filter with `eiq.v_defects` (drops Duplicate / Not a defect). `fix_version` = earliest-released fix version, with `fix_release_date`. |
| `status_changes.csv` / `eiq.status_changes` | one row per status transition | (`issue_key`, `seq`) | `seq = 1` is a synthetic *created -> Open* row. `next_changed_at` null = still in that status. `is_reopen` = Resolved/Closed -> open. |
| `releases.csv` / `eiq.releases` | one row per project version | (`project`, `version_name`) | `release_date_source`: `jira`, `train` (HDFS/MapReduce take the Hadoop Common date), `estimated` (last fix in the version, >=5 fixes), `unknown`. |
| `issue_versions.csv` / `eiq.issue_versions` | one row per issue x version x kind | | Join to releases on (`project`, `version_name`). `kind` = `fix` or `affects`. |
| `escalations_SIMULATED.csv` / `eiq.escalations` | one row per ticket | `escalation_id` | SIMULATED, already cleaned. |
| `customers_SIMULATED.csv` / `eiq.customers` | one row per customer | `customer_id` | SIMULATED. |
| `data_quality_log.csv` | one row per cleaning rule | | Rows affected per rule. |

Statuses in Apache Jira: Open, Patch Available, In Progress, Resolved, Closed, Reopened. There
is no Triage or QA status. Suggested mapping: Open/Reopened = waiting (triage), In Progress =
active, Patch Available = in review, Resolved = awaiting close.

## Change log
- **v1 (2026-11-28):** first release. `releases` keyed by `version_id`.
- **v2 (2026-11-28):** release dates rebuilt (the dump shares one version row per *name* across
  Jira instances, so 17,183 links pointed at another project's dates). `releases` is now keyed by
  (`project`, `version_name`) and adds `release_date_source`. `issue_versions` adds `project`
  and `version_name`.
