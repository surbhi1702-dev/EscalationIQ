# EscalationIQ: defect and escalation quality analytics

EscalationIQ turns raw Jira defect data into the numbers a quality team runs on: how fast
defects get fixed (MTTR median and p90), whether the backlog is growing, how old it is, how
often fixes fail (reopen rate), how many defects escape to shipped versions, which root-cause
themes drive escalations, and which open defects are most at risk right now.

It runs on **19,362 real Apache Jira bugs** from the five projects that make up the Hadoop
platform (Hadoop Common, HDFS, MapReduce, HBase, Hive), 2005 to 2013, with their full
status history. Customer escalation tickets are **simulated** and linked to the real defects
(see [Data](#data)).

```
Jira (REST API or dump) -> Python/pandas cleaning -> PostgreSQL (schema + SQL KPI views)
     -> scikit-learn (TF-IDF themes, logistic-regression risk) -> CSV / direct query -> Power BI
```

| Step | Where | What it does |
|---|---|---|
| Extract | `src/escalationiq/fetch_jira_api.py`, `extract_dump.py` | Pull issues + changelogs + versions into one raw layout |
| Clean | `src/escalationiq/clean.py` | UTC timestamps, severity normalisation, missing resolutions, duplicates, trustworthy release dates; every rule logged |
| Escalations | `src/escalationiq/escalations.py` | Generate messy, SIMULATED support tickets on real keys, then clean them |
| Store + KPIs | `sql/01_schema.sql`, `sql/02_kpi_views.sql` | PostgreSQL schema and every metric as a SQL view |
| Root cause | `src/escalationiq/root_cause.py` | TF-IDF + LSA + KMeans, 16 named themes, ranked by escalations |
| Risk | `src/escalationiq/risk_model.py` | Logistic regression with odds ratios; scores open defects |
| Report | `src/escalationiq/export_powerbi.py`, `docs/powerbi_build_spec.md` | CSVs and a page-by-page Power BI spec |
| Findings | `src/escalationiq/findings.py` -> `docs/findings.md` | Headline findings regenerated from the data |

## Dashboard (Power BI)

Built in Power BI Desktop on the PostgreSQL views (import mode). Report file: [EscalationIQ.pbix](EscalationIQ.pbix); relationships and DAX measures in [powerbi/](powerbi/).

**Overview:** KPI cards, KPIs by module, and open backlog over time.

![Overview](powerbi/page1_overview.png)

**Top 20 at-risk open defects** with the reasons behind each risk score.

![Top risks](powerbi/page2_toprisks.png)

**Escalations per 100 defects by root-cause theme** (escalations are simulated).

![Themes](powerbi/page3_themes.png)

## Headline results

Snapshot 2013-12-18, 16,558 valid defects (duplicates and "not a defect" removed).
Full write-up with talking points in [docs/findings.md](docs/findings.md).

| Metric | Value |
|---|---|
| MTTR median / p90 / mean | 5.5 d / 93.9 d / 39.5 d |
| Open defects / open > 1 year | 4,270 / 2,893 |
| Reopen rate | 5.5% |
| Defect escape rate (known origin) | 42.7% |
| Critical (S1+S2) share | 16.4% |
| Risk model, time-based test | ROC AUC 0.77, 82% precision in the top-10% watch list (base rate 49%) |

1. **Averages lie.** The mean fix time is 7.2x the median. Track median for the typical case and p90 for the tail.
2. **MapReduce is where old defects pile up.** 16.5% of defects, 29.5% of the year-old backlog, and its p90 MTTR doubled from 104 to 204 days in 2013.
3. **Critical (S2) bugs have the worst tail.** p90 149 days vs 61 for Blockers and 98 for Majors.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
createdb escalationiq                       # PostgreSQL 13+
export EIQ_DB_URL=postgresql://postgres@localhost:5432/escalationiq
python run_pipeline.py                      # ~30 s from the committed raw data
pytest -q                                   # 29 tests (DB tests skip if PostgreSQL is not running)
```

Pull fresh data from Apache Jira instead (needs internet access to issues.apache.org):

```bash
python run_pipeline.py --fetch-api --since 2019-01-01
```

Then open Power BI Desktop and follow [docs/powerbi_build_spec.md](docs/powerbi_build_spec.md).
Either connect to PostgreSQL directly (recommended, refreshes) or import `exports/powerbi/*.csv`.

## Data

**Real defects.** The committed raw data (`data/raw/*.csv.gz`) comes from the
[Jira Social Repository](https://github.com/marcoortu/jira-social-repository) (Ortu et al.,
PROMISE 2015), a published PostgreSQL dump of the Apache Software Foundation's Jira, including
the full changelog of every issue. It was used because issues.apache.org was not reachable from
the build environment. `fetch_jira_api.py` pulls the same fields from the live REST API and
writes the same file layout, so the rest of the pipeline is unchanged.

**Simulated escalations.** Apache has no customer escalation system. `escalations.py` generates
2,700 support tickets from 40 fictional customers, linked to real defect keys. A defect's
chance of being escalated depends on its real severity, watchers, votes, and whether it was
reported against a shipped version. Files and tables that hold these tickets are named
`*_SIMULATED` and every row has `is_simulated = true`. Findings 1 to 3 do not use them.

### Data problems found and fixed

All of these are counted in `data/cleaned/data_quality_log.csv`.

- **Timestamps were UTC+8, not UTC.** The dump stores naive timestamps. Comparing them with the
  offset-aware `created` field inside the raw Jira JSON kept for about 60,000 attachments showed a
  constant +8 h shift on every instance (`scripts/check_dump_timezone.py`). All times are converted to UTC.
- **Release dates belonged to other projects.** The dump keeps one version row per version
  *name* across all Jira instances, so Hive "0.10.0" pointed at a JBoss version dated 2014.
  17,183 version links were affected. Release dates are now taken only from the project's own
  row, from the Hadoop release train (HDFS and MapReduce ship with Hadoop Common), or estimated
  from the last fix in that version. The estimate puts Hadoop 0.1.0 at 2006-04-08, close to its
  real early-April 2006 release.
- **Severity labels differ by source.** Jira priorities (Blocker...Trivial), Cassandra-style
  (Urgent/High/Normal/Low) and support-agent text ("P1", "Sev-2", "crit ") all map to S1 to S5.
  1,764 bugs were re-prioritised after triage, so the triage-time severity is kept separately.
- **Duplicates.** 1,518 bugs closed as Duplicate are left out of the KPIs. 23 more are flagged as
  possible duplicates (same title, same module, within 30 days). 119 re-submitted escalation
  tickets are dropped.
- **Messy escalation export.** Three timestamp formats in three time zones (including an
  ambiguous daylight-saving hour), lower-case or padded keys, 32 tickets pointing at keys that
  do not exist, and missing customer tiers.
- **Missing resolution dates.** The pipeline fills a missing `resolved_at` from the last
  Resolved/Closed transition. This dump had none, but the API path can.
- **Components are sparse.** The dump only records component *changes*, so 89% of bugs have no
  component. Breakdowns use module (project) instead. The API path returns full components.

## Repository layout

```
data/raw/            raw extract (common layout for dump and API), gzip CSV
data/cleaned/        cleaned tables + data_quality_log.csv  (the shared data contract)
exports/powerbi/     one CSV per Power BI table
exports/models/      model coefficients, metrics, k sweep
sql/                 schema, KPI views, model views
src/escalationiq/    pipeline code
docs/                metric definitions, Power BI spec, findings, interview prep, data contract
tests/               unit tests for cleaning + KPI invariants against the database
```

## Tech choices (short version)

PostgreSQL for `percentile_cont`, CTEs and window functions (p90 MTTR, running backlog).
pandas for row-level cleaning, SQL for metric logic, so every KPI is defined once and Power BI
reads the same definitions. TF-IDF + KMeans because defect titles are short and technical,
and every theme can be explained by its top words. Logistic regression because each
coefficient is an odds ratio a QA lead can check. No Airflow, Spark or deep learning: the data
is 20k rows, and a simpler pipeline is easier to run and explain.
More in [docs/interview_prep.md](docs/interview_prep.md).

## Related

ReleaseGuard (release-readiness and SLA tracker) reuses this project's cleaned tables;
the contract is in [docs/data_contract.md](docs/data_contract.md).
