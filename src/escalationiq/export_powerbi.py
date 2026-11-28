"""Export the KPI views to CSV for Power BI (Import mode).

If you connect Power BI straight to PostgreSQL instead (recommended for refresh),
use the same view names: each CSV below is exactly 'SELECT * FROM eiq.<view>'.
"""
import shutil
import pandas as pd
import psycopg2
from . import config

VIEWS = {
    "kpi_overview": "SELECT * FROM eiq.v_kpi_overview",
    "mttr_monthly": "SELECT * FROM eiq.v_mttr_monthly ORDER BY module, resolved_month",
    "mttr_by_severity": "SELECT coalesce(module,'All modules') module, severity_norm, fixed_defects, "
                        "mttr_median_days, mttr_p90_days FROM eiq.v_mttr_by_severity",
    "arrival_closure_monthly": "SELECT * FROM eiq.v_arrival_closure_monthly ORDER BY module, month",
    "backlog_aging": "SELECT * FROM eiq.v_backlog_aging",
    "reopen_rate": "SELECT coalesce(module,'All modules') module, created_year, ever_resolved, reopened, "
                   "reopen_rate_pct FROM eiq.v_reopen_rate WHERE created_year IS NOT NULL",
    "escape_rate": "SELECT coalesce(module,'All modules') module, created_year, defects_with_known_origin, "
                   "escaped_defects, caught_before_release, escape_rate_pct FROM eiq.v_escape_rate "
                   "WHERE created_year IS NOT NULL",
    "critical_share": "SELECT coalesce(module,'All modules') module, coalesce(component,'(all)') component, "
                      "defects, critical_defects, critical_share_pct FROM eiq.v_critical_share",
    "escalation_drivers": "SELECT * FROM eiq.v_escalation_drivers",
    "theme_ranking": "SELECT * FROM eiq.v_theme_ranking ORDER BY escalation_rank",
    "theme_by_module": "SELECT * FROM eiq.v_theme_by_module",
    "open_risk": "SELECT * FROM eiq.v_open_risk ORDER BY risk_rank",
    "top20_at_risk": "SELECT * FROM eiq.v_open_risk WHERE risk_rank <= 20 ORDER BY risk_rank",
    "fact_defects": """SELECT d.issue_key, d.module, d.component, d.summary, d.severity_norm, d.severity_rank,
                              d.is_critical, d.status, d.status_category, d.resolution_category, d.is_resolved,
                              d.is_fixed, d.created_at, d.resolved_at, d.created_month, d.resolved_month,
                              d.ttr_days, d.reopen_count, d.is_reopened, d.found_in_field, d.affects_version,
                              d.fix_version, d.watchers, d.votes, t.theme_label, r.risk_score, r.risk_tier,
                              'https://issues.apache.org/jira/browse/' || d.issue_key AS jira_url
                       FROM eiq.v_defects d
                       LEFT JOIN eiq.issue_themes it USING (issue_key)
                       LEFT JOIN eiq.root_cause_themes t USING (theme_id)
                       LEFT JOIN eiq.risk_scores r USING (issue_key)""",
    "fact_escalations_SIMULATED": "SELECT * FROM eiq.escalations",
    "dim_module": "SELECT DISTINCT project, module FROM eiq.issues ORDER BY module",
}


def export(conn=None):
    conn = conn or psycopg2.connect(config.DB_URL)
    config.EXPORTS.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for name, sql in VIEWS.items():
        df = pd.read_sql(sql, conn)
        for c in df.columns:
            if isinstance(df[c].dtype, pd.DatetimeTZDtype):
                df[c] = df[c].dt.tz_convert("UTC").dt.tz_localize(None)   # Power BI reads naive datetimes
            elif df[c].dtype == float:
                df[c] = df[c].round(3)
        df.to_csv(config.EXPORTS / f"{name}.csv", index=False)
        sizes[name] = len(df)
    shutil.copy(config.MODELS / "risk_model_coefficients.csv", config.EXPORTS / "risk_model_coefficients.csv")
    shutil.copy(config.DATA_CLEAN / "data_quality_log.csv", config.EXPORTS / "data_quality_log.csv")
    return sizes


if __name__ == "__main__":
    print(export())
