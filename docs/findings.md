# Three findings you can say out loud

All numbers come from `python run_pipeline.py` and are regenerated on every run.
Data: 16,558 valid defects (real Apache Jira bugs, duplicates and "not a defect"
closures removed) across the 5 Hadoop-platform modules, snapshot 2013-12-18.

## 1. The average fix time hides the real problem: the long tail
- Median MTTR is **5.5 days**, but the mean is **39.5 days** (7.2x the median)
  and p90 is **93.9 days** (11,721 fixed defects).
- Half of all defects are fixed within a week; one in ten takes over three months.
- **Say it:** "If I had reported the average, leadership would think a typical fix takes
  40 days. It actually takes 5. The real risk is the 10% of defects that take
  more than 94 days, so I track median for the typical case and p90 for the tail."

## 2. MapReduce is where old defects pile up, and its tail doubled in 2013
- MapReduce has **16.5%** of defects but **24.8%** of the
  open backlog and **29.5%** of defects open for more than a year
  (853 defects).
- Its p90 MTTR went from **104 days in 2012 to 204 days in 2013**
  (2.0x), while the median only moved from
  6.5 to 8.3 days.
- Likely context (check before you claim it): during 2012-13 Hadoop development moved to YARN / MapReduce v2,
  so old MapReduce v1 defects got less attention.
- **Say it:** "MapReduce is 1 in 6 defects but 3 in 10 of the year-old backlog, and its slowest
  fixes took twice as long in 2013. Typical fixes did not slow down, so this is a neglected tail,
  not a capacity problem. I would run a backlog-triage sprint there first."

## 3. Critical (S2) defects have the worst tail of any severity
- p90 MTTR: S1 Blocker **61 d**, S2 Critical **149 d**,
  S3 Major **98 d**. Medians are all close (5.1
  to 6.7 d).
- Blockers get dropped-everything treatment. Criticals do not: one in ten waits about
  5 months, longer than ordinary Major bugs.
- **Say it:** "Triage works for Blockers, but Critical bugs fall through the gap. One in ten
  Criticals waits about five months, longer than a normal Major bug. I would add an SLA alert on
  Criticals older than 30 days."

## Supporting facts (real data)
- Reopened defects take a median **21.5 days** to fix vs **5.1** for
  defects fixed first time (4.3x).
- Hive's 2013 arrivals (1137) outran its closures (785), so its backlog grew by
  352 in one year.
- Risk model (time-based test, filed 2012 to mid-2013): ROC AUC **0.767**,
  and **82%** of the top-10% watch list really were problem fixes
  (base rate 49%).

## Escalation view (SIMULATED tickets, say so if you use it)
Themes with the most escalations per 100 defects:
- NameNode and DataNode block handling: 24.1 per 100 defects (7.96% of escalations from 5.09% of defects), p90 MTTR 152 d
- JobTracker and job history: 21.1 per 100 defects (6.0% of escalations from 4.37% of defects), p90 MTTR 127 d
- Map/reduce task execution: 19.4 per 100 defects (6.12% of escalations from 4.87% of defects), p90 MTTR 114 d

The escalation tickets are generated from real defect attributes (severity, watchers, votes,
shipped-version flag), so this ranking shows how the method works, not real customer behaviour.
