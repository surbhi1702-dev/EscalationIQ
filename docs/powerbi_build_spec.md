# Power BI build spec

Build time: about one working day the first time. Four pages plus an optional data-quality
page. Every number on the dashboard must match `docs/findings.md`. If one doesn't, the
dashboard has a bug, not the data.

## 1. Get the data in

**Option A, direct to PostgreSQL (recommended, refreshes with the pipeline)**
1. Home > Get data > PostgreSQL database. Server `localhost`, database `escalationiq`, mode **Import**.
2. Tick these views and tables in schema `eiq`:
   `v_kpi_overview`, `v_mttr_monthly`, `v_mttr_by_severity`, `v_arrival_closure_monthly`,
   `v_backlog_aging`, `v_reopen_rate`, `v_escape_rate`, `v_critical_share`, `v_escalation_drivers`,
   `v_theme_ranking`, `v_theme_by_module`, `v_open_risk`, `escalations`, `releases`.
   For the defect fact table use Advanced options > SQL statement and paste the
   `fact_defects` query from `src/escalationiq/export_powerbi.py`.
3. If Power BI asks for Npgsql, install the version it names, or use Option B.

**Option B, CSV**
Get data > Text/CSV, one file at a time from `exports/powerbi/`. In Power Query, check types:
datetimes (`created_at`, `resolved_at`, `opened_at`, `month`, `created_month`, `resolved_month`)
as Date/Time or Date, `*_pct` and `*_days` as Decimal, `is_*` as True/False.
Rename the queries to drop the `.csv` suffix.

> In what follows, table names are the CSV names (`fact_defects`, `kpi_overview`, ...). With
> Option A, use the matching `v_` view.

## 2. Data model

| From | To | Cardinality | Notes |
|---|---|---|---|
| `dim_module[module]` | `fact_defects[module]` | 1 : * | single direction |
| `dim_module[module]` | `arrival_closure_monthly`, `mttr_monthly`, `backlog_aging`, `reopen_rate`, `escape_rate`, `open_risk`, `theme_by_module` `[module]` | 1 : * | so one module slicer filters every page |
| `fact_defects[issue_key]` | `fact_escalations_SIMULATED[issue_key]` | 1 : * | |
| `Date[Date]` | `fact_defects[created_month]` | 1 : * | active |
| `Date[Date]` | `fact_defects[resolved_month]` | 1 : * | **inactive**, use with `USERELATIONSHIP` |

Leave `kpi_overview` unrelated, since it already has one row per module plus "All modules".

Date table (Modeling > New table):

```DAX
Date =
ADDCOLUMNS (
    CALENDAR ( DATE ( 2005, 1, 1 ), DATE ( 2013, 12, 31 ) ),
    "Year", YEAR ( [Date] ),
    "Quarter", "Q" & QUARTER ( [Date] ) & " " & YEAR ( [Date] ),
    "Month", FORMAT ( [Date], "MMM yyyy" ),
    "MonthSort", YEAR ( [Date] ) * 100 + MONTH ( [Date] )
)
```

## 3. Measures (create a `_Measures` table)

These recompute on `fact_defects`, so they react to every slicer. They must match the SQL
views at "All modules". Check that before you build visuals.

```DAX
Defects = COUNTROWS ( fact_defects )
Open Defects = CALCULATE ( [Defects], fact_defects[is_resolved] = FALSE () )
Open Critical = CALCULATE ( [Open Defects], fact_defects[is_critical] = TRUE () )

MTTR Median (d) =
CALCULATE ( MEDIAN ( fact_defects[ttr_days] ), fact_defects[is_fixed] = TRUE () )

MTTR p90 (d) =
CALCULATE (
    PERCENTILEX.INC ( FILTER ( fact_defects, fact_defects[is_fixed] ), fact_defects[ttr_days], 0.9 )
)

MTTR Mean (d) = CALCULATE ( AVERAGE ( fact_defects[ttr_days] ), fact_defects[is_fixed] = TRUE () )

Reopen Rate % =
DIVIDE (
    CALCULATE ( [Defects], fact_defects[is_reopened] = TRUE () ),
    CALCULATE ( [Defects], fact_defects[is_resolved] = TRUE () || fact_defects[is_reopened] = TRUE () )
)

Escape Rate % =
DIVIDE (
    CALCULATE ( [Defects], fact_defects[found_in_field] = TRUE () ),
    CALCULATE ( [Defects], NOT ISBLANK ( fact_defects[found_in_field] ) )
)

Critical Share % = DIVIDE ( CALCULATE ( [Defects], fact_defects[is_critical] = TRUE () ), [Defects] )

Arrivals = [Defects]
Closures =
CALCULATE ( [Defects], fact_defects[is_resolved] = TRUE (),
            USERELATIONSHIP ( 'Date'[Date], fact_defects[resolved_month] ) )

Escalations (sim) = COUNTROWS ( fact_escalations_SIMULATED )
Escalations per 100 Defects = DIVIDE ( [Escalations (sim)], [Defects] ) * 100
```

Format the `%` measures as Percentage with 1 decimal place, and the day measures as Decimal with 1 decimal place.

Check at "All modules": Defects 16,558, Open 4,270, MTTR median 5.5, p90 93.9, Reopen 5.5%,
Escape 42.7%, Critical 16.4%. (`PERCENTILEX.INC` and PostgreSQL's `percentile_cont` both
interpolate, so they should match to one decimal place.)

## 4. Pages

Canvas 16:9. Use one accent colour for "this module" and grey for the rest. Use red only for the High
risk tier. Put a text box with the data note on every page: *"Real Apache Jira defects
(Hadoop platform, 2005 to 2013). Escalations are simulated."*

### Page 1: Overview ("Is quality getting better or worse?")
| Visual | Fields | Notes |
|---|---|---|
| Slicer (tiles) | `dim_module[module]` | top bar; syncs to all pages |
| 6 cards | Open Defects, Open Critical, MTTR Median (d), MTTR p90 (d), Reopen Rate %, Escape Rate % | put the median and p90 cards side by side |
| Line + clustered column | X `Date[Month]` (last 36 months), columns Arrivals and Closures, line `arrival_closure_monthly[open_backlog]` (sum) | title: "Arrivals vs closures"; the gap is the story |
| Column chart | `backlog_aging[age_bucket]` (sort by `age_bucket_order`), count of `issue_key` | title: "Open backlog by age" |
| Table | `kpi_overview` all columns | conditional formatting: data bars on `open_over_1y`, `mttr_p90_days` |

### Page 2: Module drill-down ("Where is it slow, and why?")
| Visual | Fields | Notes |
|---|---|---|
| Slicer | module (synced), severity | |
| Line chart | X `Date[Quarter]` on resolved date, MTTR Median and MTTR p90 | use `USERELATIONSHIP` variant measures or `mttr_monthly`; show both lines, p90 dashed |
| Clustered bar | `mttr_by_severity`: severity_norm, mttr_median_days and mttr_p90_days | this shows Finding 3 |
| Column | `reopen_rate[created_year]`, `reopen_rate_pct` | |
| Column | `escape_rate[created_year]`, `escape_rate_pct` | tooltip: defects_with_known_origin |
| Matrix | `critical_share` module > component, defects, critical_share_pct | note in subtitle: component known for 11% |
| Drill-through page | target "Defect list": table of `fact_defects` (key, summary, severity, status, ttr_days, `jira_url` as web URL) | right-click any bar > Drill through |

### Page 3: Root cause ("What kinds of defect drive escalations?")
| Visual | Fields | Notes |
|---|---|---|
| Bar chart | `theme_ranking[theme_label]`, `escalations_per_100_defects` (sorted) | main visual |
| Scatter | X `share_of_defects_pct`, Y `share_of_escalations_pct`, size `mttr_p90_days`, details `theme_label` | add a y = x reference line: themes above it punch above their weight |
| Matrix heat map | rows `theme_by_module[theme_label]`, columns module, values `defects` | background colour scale |
| Table | theme_label, top_terms, defects, critical_share_pct, mttr_p90_days | lets a reviewer see why a theme got its name |

### Page 4: Top 20 at-risk defects ("What should we fix next?")
| Visual | Fields | Notes |
|---|---|---|
| Table | `open_risk` filtered to `risk_rank <= 20`: risk_rank, issue_key, module, severity_norm, age_days, risk_score, escalations, top_reasons, jira_url | data bars on risk_score; jira_url as Web URL |
| Donut | `open_risk[risk_tier]`, count | High red, Medium amber, Low grey |
| Bar chart | `risk_model_coefficients[feature]`, `odds_ratio` | sort descending; add a constant line at 1.0; title "What raises the odds of a slow fix" |
| Text box (model card) | "Logistic regression, trained on bugs filed before 2012, tested on 2012 to mid-2013. AUC 0.77. 82% of the top 10% were slow or reopened (base rate 49%). Uses only what is known within 48 h of filing." | |
| Slicers | module, risk_tier, age bucket | |

### Page 5 (optional): Data quality
Table of `data_quality_log` and a bar of `releases[release_date_source]`. This is the page
that shows you checked the data before reporting on it.

## 5. Finish
- Turn on Edit interactions so the module slicer filters everything, but stops the cards on page 4
  from filtering the coefficient chart.
- Add tooltips with the definition text from `docs/metric_definitions.md` to each card.
- File > Export > PDF for a static copy to bring to the interview.
- Rehearse the 5-minute walkthrough in `docs/interview_prep.md`.
