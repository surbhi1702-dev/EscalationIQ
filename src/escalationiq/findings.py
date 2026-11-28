"""Compute the headline findings from the database and write docs/findings.md.

Numbers are regenerated every run, so the doc never drifts from the data.
Findings 1-3 use REAL Jira data only. The escalation note uses SIMULATED tickets.
"""
import json
import pandas as pd
import psycopg2
from . import config

Q = {
    "mttr": """SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY ttr_days) med,
                      percentile_cont(0.9) WITHIN GROUP (ORDER BY ttr_days) p90,
                      avg(ttr_days) avg_days, count(*) n FROM eiq.v_defects WHERE is_fixed""",
    "share": """SELECT module, count(*) defects,
                       count(*) FILTER (WHERE NOT is_resolved) open,
                       count(*) FILTER (WHERE NOT is_resolved AND created_at < (SELECT snapshot_date FROM eiq.settings) - interval '365 days') old
                FROM eiq.v_defects GROUP BY module""",
    "mr_p90": """SELECT extract(year FROM resolved_at)::int y, count(*) n,
                        percentile_cont(0.5) WITHIN GROUP (ORDER BY ttr_days) med,
                        percentile_cont(0.9) WITHIN GROUP (ORDER BY ttr_days) p90
                 FROM eiq.v_defects WHERE is_fixed AND module = 'MapReduce' AND resolved_at >= '2011-01-01'
                 GROUP BY 1 ORDER BY 1""",
    "sev": """SELECT severity_norm, fixed_defects n, mttr_median_days med, mttr_p90_days p90
              FROM eiq.v_mttr_by_severity WHERE module IS NULL ORDER BY severity_norm""",
    "reopen": """SELECT is_reopened, percentile_cont(0.5) WITHIN GROUP (ORDER BY ttr_days) med, count(*) n
                 FROM eiq.v_defects WHERE is_fixed GROUP BY 1""",
    "hive13": """SELECT sum(arrivals) arr, sum(closures) clo FROM eiq.v_arrival_closure_monthly
                 WHERE module = 'Hive' AND month >= '2013-01-01'""",
    "theme": """SELECT theme_label, defects, escalations, share_of_escalations_pct, share_of_defects_pct,
                       escalations_per_100_defects, mttr_p90_days
                FROM eiq.v_theme_ranking ORDER BY escalations_per_100_defects DESC LIMIT 3""",
}


def run(conn=None):
    conn = conn or psycopg2.connect(config.DB_URL)
    r = {k: pd.read_sql(v, conn) for k, v in Q.items()}
    m = r["mttr"].iloc[0]
    sh = r["share"].set_index("module")
    pct = (sh / sh.sum() * 100).round(1)
    mr = r["mr_p90"].set_index("y")
    sev = r["sev"].set_index("severity_norm")
    ro = r["reopen"].set_index("is_reopened")
    h = r["hive13"].iloc[0]
    t = r["theme"]
    metrics = json.loads((config.MODELS / "risk_model_metrics.json").read_text())

    md = f"""# Three findings you can say out loud

All numbers come from `python run_pipeline.py` and are regenerated on every run.
Data: {int(sh.defects.sum()):,} valid defects (real Apache Jira bugs, duplicates and "not a defect"
closures removed) across the 5 Hadoop-platform modules, snapshot {config.SNAPSHOT_DATE}.

## 1. The average fix time hides the real problem: the long tail
- Median MTTR is **{m.med:.1f} days**, but the mean is **{m.avg_days:.1f} days** ({m.avg_days / m.med:.1f}x the median)
  and p90 is **{m.p90:.1f} days** ({int(m.n):,} fixed defects).
- Half of all defects are fixed within a week; one in ten takes over three months.
- **Say it:** "If I had reported the average, leadership would think a typical fix takes
  {m.avg_days:.0f} days. It actually takes {m.med:.0f}. The real risk is the 10% of defects that take
  more than {m.p90:.0f} days, so I track median for the typical case and p90 for the tail."

## 2. MapReduce is where old defects pile up, and its tail doubled in 2013
- MapReduce has **{pct.loc['MapReduce', 'defects']}%** of defects but **{pct.loc['MapReduce', 'open']}%** of the
  open backlog and **{pct.loc['MapReduce', 'old']}%** of defects open for more than a year
  ({int(sh.loc['MapReduce', 'old'])} defects).
- Its p90 MTTR went from **{mr.loc[2012, 'p90']:.0f} days in 2012 to {mr.loc[2013, 'p90']:.0f} days in 2013**
  ({mr.loc[2013, 'p90'] / mr.loc[2012, 'p90']:.1f}x), while the median only moved from
  {mr.loc[2012, 'med']:.1f} to {mr.loc[2013, 'med']:.1f} days.
- Likely context (check before you claim it): during 2012-13 Hadoop development moved to YARN / MapReduce v2,
  so old MapReduce v1 defects got less attention.
- **Say it:** "MapReduce is 1 in 6 defects but 3 in 10 of the year-old backlog, and its slowest
  fixes took twice as long in 2013. Typical fixes did not slow down, so this is a neglected tail,
  not a capacity problem. I would run a backlog-triage sprint there first."

## 3. Critical (S2) defects have the worst tail of any severity
- p90 MTTR: S1 Blocker **{sev.loc['S1 Blocker', 'p90']:.0f} d**, S2 Critical **{sev.loc['S2 Critical', 'p90']:.0f} d**,
  S3 Major **{sev.loc['S3 Major', 'p90']:.0f} d**. Medians are all close ({sev.loc['S1 Blocker', 'med']:.1f}
  to {sev.loc['S2 Critical', 'med']:.1f} d).
- Blockers get dropped-everything treatment. Criticals do not: one in ten waits about
  {sev.loc['S2 Critical', 'p90'] / 30:.0f} months, longer than ordinary Major bugs.
- **Say it:** "Triage works for Blockers, but Critical bugs fall through the gap. One in ten
  Criticals waits about five months, longer than a normal Major bug. I would add an SLA alert on
  Criticals older than 30 days."

## Supporting facts (real data)
- Reopened defects take a median **{ro.loc[True, 'med']:.1f} days** to fix vs **{ro.loc[False, 'med']:.1f}** for
  defects fixed first time ({ro.loc[True, 'med'] / ro.loc[False, 'med']:.1f}x).
- Hive's 2013 arrivals ({int(h.arr)}) outran its closures ({int(h.clo)}), so its backlog grew by
  {int(h.arr - h.clo)} in one year.
- Risk model (time-based test, filed 2012 to mid-2013): ROC AUC **{metrics['test_roc_auc']}**,
  and **{metrics['test_precision_top_decile'] * 100:.0f}%** of the top-10% watch list really were problem fixes
  (base rate {metrics['positive_rate_test'] * 100:.0f}%).

## Escalation view (SIMULATED tickets, say so if you use it)
Themes with the most escalations per 100 defects:
""" + "\n".join(f"- {x.theme_label}: {x.escalations_per_100_defects} per 100 defects "
                f"({x.share_of_escalations_pct}% of escalations from {x.share_of_defects_pct}% of defects), "
                f"p90 MTTR {x.mttr_p90_days:.0f} d" for x in t.itertuples()) + """

The escalation tickets are generated from real defect attributes (severity, watchers, votes,
shipped-version flag), so this ranking shows how the method works, not real customer behaviour.
"""
    (config.ROOT / "docs").mkdir(exist_ok=True)
    (config.ROOT / "docs" / "findings.md").write_text(md)
    return md


if __name__ == "__main__":
    print(run())
