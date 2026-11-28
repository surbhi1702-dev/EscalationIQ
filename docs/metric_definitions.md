# Metric definitions

Every metric is computed in SQL (`sql/02_kpi_views.sql`, `sql/03_model_views.sql`). This page
says what each one means, how it is calculated, and what it deliberately leaves out.

## Common rules

| Rule | Definition |
|---|---|
| **Defect** | A Jira issue of type *Bug* in HADOOP, HDFS, MAPREDUCE, HBASE or HIVE. |
| **Valid defect** (`eiq.v_defects`) | A defect that was not closed as *Duplicate* and not closed as *Not a defect* (Invalid, Not A Problem, Cannot Reproduce, Incomplete). All KPIs use valid defects. |
| **Module** | The Jira project, shown by its product name (HDFS, HBase, ...). |
| **Severity** | Jira priority mapped to S1 Blocker, S2 Critical, S3 Major, S4 Minor, S5 Trivial. `severity_norm` is the label now; `severity_initial` is the label at triage. |
| **Critical** | S1 or S2. |
| **Resolved** | Status is Resolved or Closed, whatever the resolution. |
| **Fixed** | Resolved with resolution *Fixed* or *Implemented*. |
| **Snapshot date** | 2013-12-18, the last day of activity in the data (`eiq.settings`). Ages are measured to this date, not today. |
| **Time zone** | All timestamps are UTC. Months are UTC calendar months. |

## KPIs

### MTTR (mean time to resolve): median and p90
- **Formula:** `ttr_days = resolved_at - created_at` in days, for **fixed** valid defects.
  Median = `percentile_cont(0.5)`, p90 = `percentile_cont(0.9)`.
- **Grain:** module x month of resolution (`v_mttr_monthly`), module x severity (`v_mttr_by_severity`).
- **Why median and p90 rather than the mean:** fix times are heavily right-skewed. The mean is
  39.5 days, but half of all defects are fixed in 5.5 days. The mean describes no real defect.
  The median shows the typical case, and p90 shows the slow tail that customers feel. The mean is kept in
  the view only to show how skewed the data is.
- **Excludes:** Won't fix, Duplicate and not-a-defect closures (they were not repaired, so
  including them would make MTTR look faster than it is). Reopened defects count once, from
  creation to their final resolution.
- **Caveat:** a month with few fixes has an unstable p90. Show the count next to it.

### Defect arrival vs closure
- **Arrivals:** valid defects created in the month. **Closures:** valid defects resolved in
  the month (any resolution). **Net change** = arrivals - closures.
- **Open backlog** = running sum of net change. At the snapshot month it equals the number of
  open valid defects (tested in `tests/test_kpis.py`).
- **Read it as:** arrivals above closures for several months means the backlog is growing.

### Backlog aging
- **Population:** valid defects not resolved at the snapshot date.
- **Age** = snapshot date - created date, in days. Buckets: 0-30, 31-90, 91-180, 181-365, >365 days.
- **Headline:** median age of the open backlog, and the count open for more than a year.

### Reopen rate
- **Formula:** defects reopened at least once / defects resolved at least once.
- **Reopen** = a status change from Resolved or Closed to any open status (Reopened, Open,
  In Progress, Patch Available). In this data every reopen goes through the *Reopened* status,
  but the broader rule also works for Jira workflows that send a resolved bug straight back to Open.
- **Grain:** module x year the defect was created.

### Defect escape rate
- **Question:** of the defects whose origin is known, what share was reported against a version
  that had already shipped (found in the field) instead of before release?
- **Escaped** (`found_in_field = true`): at least one *affects version* was released on or
  before the day the defect was created.
- **Caught before release** (`false`): affects versions have release dates, and all of them are
  after the defect was created.
- **Unknown** (`null`): no affects version, or none with a release date. Left out of the rate.
- **Formula:** escaped / (escaped + caught before release).
- **Caveat:** release dates come from Jira for most versions. Where Jira's date belonged to
  another project, the date was rebuilt (`releases.release_date_source`: jira, train, estimated).
  Estimated dates are the last fix in that version, so they can be a few days early.
  In open-source Jira, "found in the field" means a user hit it on a release, not a paying customer.

### Critical-defect share
- **Formula:** S1 + S2 valid defects / all valid defects, by module and by component.
- **Caveat:** component is known for 11% of defects (the dump records only component changes),
  so use the module breakdown for decisions.

### Escalation metrics (SIMULATED tickets)
- **Escalations per 100 defects** = escalation tickets / valid defects x 100.
- **Share of escalations** = a module's (or theme's) tickets / all tickets.
- **Platinum escalations** = tickets from Platinum-tier customers.
- Tickets are simulated (see `src/escalationiq/escalations.py`). Use them to show the method,
  not as evidence about real customers.

### Stage durations (shared with ReleaseGuard)
- `v_stage_durations`: one row per status visit. `days_in_stage` = time until the next status
  change, or until the snapshot if it is the current status. Row 1 for each defect is a
  synthetic *created -> Open* step, so time before the first transition is counted.

## Model outputs

### Root-cause theme
- TF-IDF over the summary (counted twice) plus the first 400 characters of the description,
  with stack traces, code blocks, URLs, numbers and project names removed. Then LSA (100
  dimensions) and KMeans with k = 16, chosen from a silhouette sweep of k = 8 to 24 and
  checked by reading the clusters. Themes were named by hand from their top terms
  (`src/escalationiq/theme_labels.json`). One theme, *General code defects*, is a catch-all (27%).
- **Theme ranking** (`v_theme_ranking`): escalations, escalations per 100 defects, critical share,
  MTTR median and p90, and escape rate per theme.

### Risk score
- **Label:** a defect is a *problem fix* if it was **not fixed within 30 days** or was **reopened**.
- **Model:** logistic regression on signals available within 48 hours of filing: triage severity, module,
  shipped-version flag, stack trace present, report length, patch posted within 48 h,
  reporter's prior bug count, module backlog when filed, and root-cause theme.
  Watchers and votes are left out because they grow while a bug stays open, so they would give away the answer.
- **Validation:** trained on defects filed before 2012, tested on defects filed from 2012 up to
  180 days before the snapshot. Test ROC AUC 0.77. 82% of the top 10% were problem fixes,
  against a 49% base rate.
- **risk_prob** = model probability. **risk_score** = 100 x risk_prob x severity weight
  (S1 1.0, S2 0.8, S3 0.5, S4 0.3, S5 0.1), so a likely-slow Blocker outranks a likely-slow Trivial.
- **risk_tier:** High = top 10% of open defects by score, Medium = next 20%, Low = the rest.
- **top_reasons:** the three features that add the most to this defect's score.
