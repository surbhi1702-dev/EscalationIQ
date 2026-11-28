-- EscalationIQ KPI views. Every metric used in Power BI is defined here, once.
-- Definitions in plain English: docs/metric_definitions.md

-- Valid defects: real bugs only. Duplicates and "not a defect" closures are excluded
-- so they do not inflate arrival counts or shorten MTTR.
CREATE OR REPLACE VIEW eiq.v_defects AS
SELECT i.*,
       date_trunc('month', i.created_at)::date  AS created_month,
       date_trunc('month', i.resolved_at)::date AS resolved_month
FROM eiq.issues i
WHERE NOT i.is_duplicate AND i.resolution_category <> 'Not a defect';

-- 1. MTTR (mean time to resolve), fixed defects only, by module and resolved month.
--    Median and p90 are the headline numbers; the mean is kept to show how skewed it is.
CREATE OR REPLACE VIEW eiq.v_mttr_monthly AS
SELECT module, resolved_month,
       count(*)                                                    AS fixed_defects,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY ttr_days)       AS mttr_median_days,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY ttr_days)       AS mttr_p90_days,
       avg(ttr_days)                                               AS mttr_mean_days
FROM eiq.v_defects WHERE is_fixed
GROUP BY module, resolved_month;

CREATE OR REPLACE VIEW eiq.v_mttr_by_severity AS
SELECT module, severity_norm,
       count(*) AS fixed_defects,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY ttr_days) AS mttr_median_days,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY ttr_days) AS mttr_p90_days
FROM eiq.v_defects WHERE is_fixed
GROUP BY ROLLUP (module), severity_norm;

-- 2. Defect arrival vs closure per month, with the running open backlog.
CREATE OR REPLACE VIEW eiq.v_arrival_closure_monthly AS
WITH months AS (
    SELECT m.module, gs::date AS month
    FROM (SELECT DISTINCT module FROM eiq.v_defects) m,
         generate_series((SELECT date_trunc('month', min(created_at)) FROM eiq.v_defects),
                         (SELECT date_trunc('month', snapshot_date) FROM eiq.settings), interval '1 month') gs
), a AS (SELECT module, created_month AS month, count(*) n FROM eiq.v_defects GROUP BY 1, 2),
   c AS (SELECT module, resolved_month AS month, count(*) n FROM eiq.v_defects WHERE is_resolved GROUP BY 1, 2)
SELECT m.module, m.month,
       coalesce(a.n, 0) AS arrivals,
       coalesce(c.n, 0) AS closures,
       coalesce(a.n, 0) - coalesce(c.n, 0) AS net_change,
       sum(coalesce(a.n, 0) - coalesce(c.n, 0)) OVER (PARTITION BY m.module ORDER BY m.month) AS open_backlog
FROM months m
LEFT JOIN a ON a.module = m.module AND a.month = m.month
LEFT JOIN c ON c.module = m.module AND c.month = m.month;

-- 3. Backlog aging: open defects at the snapshot date, bucketed by age.
CREATE OR REPLACE VIEW eiq.v_backlog_aging AS
SELECT d.issue_key, d.module, d.component, d.severity_norm, d.is_critical, d.status,
       d.created_at,
       (s.snapshot_date - d.created_at::date) AS age_days,
       CASE WHEN s.snapshot_date - d.created_at::date <= 30  THEN '0-30 d'
            WHEN s.snapshot_date - d.created_at::date <= 90  THEN '31-90 d'
            WHEN s.snapshot_date - d.created_at::date <= 180 THEN '91-180 d'
            WHEN s.snapshot_date - d.created_at::date <= 365 THEN '181-365 d'
            ELSE '>365 d' END AS age_bucket,
       CASE WHEN s.snapshot_date - d.created_at::date <= 30  THEN 1
            WHEN s.snapshot_date - d.created_at::date <= 90  THEN 2
            WHEN s.snapshot_date - d.created_at::date <= 180 THEN 3
            WHEN s.snapshot_date - d.created_at::date <= 365 THEN 4
            ELSE 5 END AS age_bucket_order
FROM eiq.v_defects d CROSS JOIN eiq.settings s
WHERE NOT d.is_resolved;

-- 4. Reopen rate: share of resolved defects that were reopened at least once.
CREATE OR REPLACE VIEW eiq.v_reopen_rate AS
SELECT module, extract(year FROM created_at)::int AS created_year,
       count(*) FILTER (WHERE is_resolved OR is_reopened)                  AS ever_resolved,
       count(*) FILTER (WHERE is_reopened)                                 AS reopened,
       round(100.0 * count(*) FILTER (WHERE is_reopened)
             / nullif(count(*) FILTER (WHERE is_resolved OR is_reopened), 0), 2) AS reopen_rate_pct
FROM eiq.v_defects
GROUP BY ROLLUP (module), created_year;

-- 5. Defect escape rate: of defects whose origin is known, the share reported against a
--    version that had already shipped (found in the field) instead of before release.
CREATE OR REPLACE VIEW eiq.v_escape_rate AS
SELECT module, extract(year FROM created_at)::int AS created_year,
       count(*) FILTER (WHERE found_in_field IS NOT NULL) AS defects_with_known_origin,
       count(*) FILTER (WHERE found_in_field)             AS escaped_defects,
       count(*) FILTER (WHERE found_in_field = false)     AS caught_before_release,
       round(100.0 * count(*) FILTER (WHERE found_in_field)
             / nullif(count(*) FILTER (WHERE found_in_field IS NOT NULL), 0), 2) AS escape_rate_pct
FROM eiq.v_defects
GROUP BY ROLLUP (module), created_year;

-- 6. Critical-defect share (S1 + S2) by module and by component.
CREATE OR REPLACE VIEW eiq.v_critical_share AS
SELECT module, component,
       count(*)                                  AS defects,
       count(*) FILTER (WHERE is_critical)       AS critical_defects,
       round(100.0 * avg(is_critical::int), 2)   AS critical_share_pct
FROM eiq.v_defects
GROUP BY GROUPING SETS ((module), (module, component), ());

-- 7. Escalation drivers (SIMULATED escalations on REAL defects).
CREATE OR REPLACE VIEW eiq.v_escalation_drivers AS
SELECT d.module,
       count(DISTINCT d.issue_key)                                   AS defects,
       count(e.escalation_id)                                        AS escalations,
       count(DISTINCT e.issue_key)                                   AS escalated_defects,
       round(100.0 * count(e.escalation_id) / count(DISTINCT d.issue_key), 2) AS escalations_per_100_defects,
       round(100.0 * count(e.escalation_id) / sum(count(e.escalation_id)) OVER (), 2) AS share_of_all_escalations_pct,
       count(e.escalation_id) FILTER (WHERE e.customer_tier = 'Platinum') AS platinum_escalations,
       count(e.escalation_id) FILTER (WHERE e.is_open)               AS open_escalations
FROM eiq.v_defects d
LEFT JOIN eiq.escalations e ON e.issue_key = d.issue_key
GROUP BY d.module;

-- 8. Time in each workflow stage (used by ReleaseGuard too). Open time uses the snapshot date.
CREATE OR REPLACE VIEW eiq.v_stage_durations AS
SELECT sc.issue_key, d.module, sc.seq, sc.to_status AS stage, sc.changed_at AS entered_at,
       coalesce(sc.next_changed_at, s.snapshot_date::timestamptz) AS left_at,
       extract(epoch FROM coalesce(sc.next_changed_at, s.snapshot_date::timestamptz) - sc.changed_at) / 86400.0
           AS days_in_stage,
       sc.next_changed_at IS NULL AS is_current
FROM eiq.status_changes sc
JOIN eiq.v_defects d USING (issue_key)
CROSS JOIN eiq.settings s;

-- 9. One-row-per-module scorecard for the Overview page.
CREATE OR REPLACE VIEW eiq.v_kpi_overview AS
WITH base AS (
    SELECT coalesce(module, 'All modules') AS module,
           count(*) AS defects,
           count(*) FILTER (WHERE NOT is_resolved) AS open_defects,
           count(*) FILTER (WHERE NOT is_resolved AND is_critical) AS open_critical,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY ttr_days) FILTER (WHERE is_fixed) AS mttr_median_days,
           percentile_cont(0.9) WITHIN GROUP (ORDER BY ttr_days) FILTER (WHERE is_fixed) AS mttr_p90_days,
           round(100.0 * count(*) FILTER (WHERE is_reopened)
                 / nullif(count(*) FILTER (WHERE is_resolved OR is_reopened), 0), 2) AS reopen_rate_pct,
           round(100.0 * count(*) FILTER (WHERE found_in_field)
                 / nullif(count(*) FILTER (WHERE found_in_field IS NOT NULL), 0), 2) AS escape_rate_pct,
           round(100.0 * avg(is_critical::int), 2) AS critical_share_pct
    FROM eiq.v_defects GROUP BY ROLLUP (module)
), aging AS (
    SELECT coalesce(module, 'All modules') AS module,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY age_days) AS backlog_median_age_days,
           count(*) FILTER (WHERE age_days > 365) AS open_over_1y
    FROM eiq.v_backlog_aging GROUP BY ROLLUP (module)
), esc AS (
    SELECT coalesce(module, 'All modules') AS module, count(*) AS escalations
    FROM eiq.escalations GROUP BY ROLLUP (module)
)
SELECT b.*, a.backlog_median_age_days, a.open_over_1y, coalesce(e.escalations, 0) AS escalations_simulated
FROM base b LEFT JOIN aging a USING (module) LEFT JOIN esc e USING (module);
