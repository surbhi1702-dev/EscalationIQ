-- Views over the model outputs (root-cause themes and risk scores).

-- Root-cause themes ranked by the (simulated) escalations they drive, with real-data context.
CREATE OR REPLACE VIEW eiq.v_theme_ranking AS
WITH e AS (SELECT issue_key, count(*) AS n_esc FROM eiq.escalations GROUP BY issue_key)
SELECT t.theme_id, t.theme_label, t.top_terms,
       count(*)                                         AS defects,
       coalesce(sum(e.n_esc), 0)                        AS escalations,
       round(100.0 * coalesce(sum(e.n_esc), 0) / sum(coalesce(sum(e.n_esc), 0)) OVER (), 2) AS share_of_escalations_pct,
       round(100.0 * count(*) / sum(count(*)) OVER (), 2)                                 AS share_of_defects_pct,
       round(100.0 * coalesce(sum(e.n_esc), 0) / count(*), 1)                             AS escalations_per_100_defects,
       round(100.0 * avg(d.is_critical::int), 2)        AS critical_share_pct,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY d.ttr_days) FILTER (WHERE d.is_fixed) AS mttr_median_days,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY d.ttr_days) FILTER (WHERE d.is_fixed) AS mttr_p90_days,
       round(100.0 * count(*) FILTER (WHERE d.found_in_field)
             / nullif(count(*) FILTER (WHERE d.found_in_field IS NOT NULL), 0), 2)       AS escape_rate_pct,
       count(*) FILTER (WHERE NOT d.is_resolved)        AS open_defects,
       rank() OVER (ORDER BY coalesce(sum(e.n_esc), 0) DESC) AS escalation_rank
FROM eiq.issue_themes it
JOIN eiq.root_cause_themes t USING (theme_id)
JOIN eiq.v_defects d USING (issue_key)
LEFT JOIN e USING (issue_key)
GROUP BY t.theme_id, t.theme_label, t.top_terms;

-- Theme x module heat map.
CREATE OR REPLACE VIEW eiq.v_theme_by_module AS
SELECT t.theme_label, d.module, count(*) AS defects,
       count(e.escalation_id) AS escalations
FROM eiq.issue_themes it
JOIN eiq.root_cause_themes t USING (theme_id)
JOIN eiq.v_defects d USING (issue_key)
LEFT JOIN eiq.escalations e USING (issue_key)
GROUP BY 1, 2;

-- Open defects with their risk score, age and escalation load. The dashboard's
-- "Top 20 at-risk" page is this view ordered by risk_score.
CREATE OR REPLACE VIEW eiq.v_open_risk AS
SELECT r.issue_key, d.module, d.component, d.summary, d.severity_norm, d.status,
       d.created_at, (s.snapshot_date - d.created_at::date) AS age_days,
       t.theme_label, r.risk_prob, r.risk_score, r.risk_tier, r.top_reasons,
       coalesce(e.n_esc, 0) AS escalations, coalesce(e.n_platinum, 0) AS platinum_escalations,
       d.watchers, d.votes,
       'https://issues.apache.org/jira/browse/' || r.issue_key AS jira_url,
       rank() OVER (ORDER BY r.risk_score DESC, coalesce(e.n_esc, 0) DESC, d.created_at DESC) AS risk_rank
FROM eiq.risk_scores r
JOIN eiq.v_defects d USING (issue_key)
CROSS JOIN eiq.settings s
LEFT JOIN eiq.issue_themes it USING (issue_key)
LEFT JOIN eiq.root_cause_themes t USING (theme_id)
LEFT JOIN (SELECT issue_key, count(*) n_esc, count(*) FILTER (WHERE customer_tier = 'Platinum') n_platinum
           FROM eiq.escalations GROUP BY issue_key) e USING (issue_key);
