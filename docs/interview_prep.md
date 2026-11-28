# EscalationIQ: interview prep

## 30-second pitch
"I built a defect-quality analytics pipeline on 19,000 real Apache Jira bugs from the Hadoop
platform. Python cleans the data, PostgreSQL holds the schema and all KPI logic as SQL views, and
Power BI shows MTTR, backlog aging, reopen rate, escape rate and critical share per module. On top
of that I grouped the defects into 16 root-cause themes with TF-IDF clustering, ranked them by
escalations, and built an explainable risk score that flags open defects likely to become slow
fixes. The most useful finding was that the average fix time is seven times the median, so the
real problem is the slow tail. That tail is concentrated in MapReduce and in Critical-severity bugs."

## 5-minute demo script
1. **Overview page (60 s).** "Six numbers a quality lead checks every week. Median MTTR is 5.5
   days but p90 is 94. Arrivals have outrun closures every year since 2009, by about 1,000 a year lately, so the backlog keeps growing,
   and 2,900 defects are over a year old."
2. **Module drill-down (90 s).** Click MapReduce. "One in six defects, but three in ten of the
   year-old backlog. Its p90 doubled in 2013 while the median barely moved, so the slowdown is
   in the tail, not in the team's capacity." Show the severity chart: "Critical bugs have a 149-day p90,
   worse than Majors. Blockers are handled, Criticals fall through the gap."
3. **Root cause (60 s).** "I clustered defect text into 16 themes. NameNode and DataNode block
   handling is 5% of defects but 8% of escalations, with a 152-day p90. Escalations are
   simulated, so this page shows the method. On Dell's real data it would show the real drivers."
4. **Top 20 at-risk (60 s).** "Logistic regression on what's known within 48 hours of filing. Each bar is
   an odds ratio. A patch posted within 48 hours cuts the odds of a slow fix to 0.13x. On bugs it had never
   seen, 82% of its top 10% really were slow or reopened, against a 49% base rate."
5. **Close (30 s).** "Everything refreshes from one command. Metric definitions are written
   down, and every cleaning rule is logged with a row count."

## Why this tech
| Choice | Answer |
|---|---|
| Apache Jira data | Real enterprise-style defects with priorities, versions and full changelogs. Dell uses Jira, so the same pipeline works on their export. |
| PostgreSQL | The JD asks for SQL on relational databases. I needed `percentile_cont` for p90, window functions for the running backlog, and CTEs. SQLite has no percentile function. |
| Python/pandas for cleaning, SQL for KPIs | Cleaning is row-level and messy (time zones, labels, text), and pandas is good at that. KPIs should be defined once in a place Power BI and other tools read directly. The split is deliberate. |
| TF-IDF + KMeans (with LSA) | Defect titles are short and technical, so exact words carry the signal. It runs in 20 seconds on a laptop, and each theme is explained by its top words. Plain KMeans on sparse TF-IDF put half the bugs in one vague cluster. Reducing to 100 LSA dimensions first fixed that. |
| Logistic regression | Each coefficient is an odds ratio a QA lead can check ("Blockers have 0.36x the odds of a slow fix"). In a quality role a model people trust beats a small accuracy gain. |
| Power BI | Named in the JD, and it connects straight to PostgreSQL so the dashboard refreshes. |

**Considered and rejected:** Airflow, Spark and deep learning. The data is 20,000 rows and the
pipeline runs in 30 seconds, so a scheduler or cluster adds things to maintain without adding
value. I'd add a scheduler only when there are several sources on different schedules.
I didn't use sentence embeddings for the themes because TF-IDF was already interpretable and fast. Say
you would test embeddings if the catch-all theme mattered, but **do not say you tried them**
unless you actually run that experiment.

## Questions you will probably get

**Why median and p90, not the average?**
Fix times are right-skewed. The mean is 39.5 days and the median is 5.5. One bug open for three years
moves the mean, but it doesn't change the typical experience. The median describes the typical case and p90 the
tail customers complain about. I keep the mean in the view only to show the skew.

**How did you handle messy timestamps?**
Three problems. First, the dump stored naive timestamps. I compared them with the
offset-aware timestamp inside the raw Jira JSON for about 60,000 attachments and found a
constant +8 hours, so I converted everything to UTC. Second, the escalation export had three formats in
three time zones. I parsed each one with its zone. Third, one ticket fell on an ambiguous daylight-saving hour in
Chicago, which pandas refuses to guess. I resolved it to the first occurrence and logged it.

**What was the hardest data problem?**
Release dates. Escape rate for Hive came out at 8%, which made no sense. I traced it to the
dump keeping one version row per version *name* across all Jira instances, so Hive "0.10.0"
was pointing at a JBoss project's version dated 2014. 17,000 version links were affected. I
rebuilt release dates from the project's own row, from the Hadoop release train, or from
the last fix in the version. Then I checked the estimate on a release I knew: it put Hadoop 0.1.0
at 8 April 2006, and the real release was early April 2006.
*(This is your best story. It shows you didn't trust a number just because it was computed.)*

**How do you define defect escape rate without customer data?**
A defect escaped if it was reported against a version that had already shipped. It was caught
before release if every affected version was released after the report. If the origin isn't known
I leave the defect out rather than guess. That covers 9,900 of 16,600 valid defects.

**The escalations are simulated. Isn't that a problem?**
Yes, and I say so on every page. Apache has no customer escalation system. I generated
tickets on the real defect keys, and the escalation probability depends on real attributes:
severity, watchers, votes, and whether the bug was in a shipped release. My three main findings
don't use them. The escalation pages show that the pipeline works, and on Dell's data they would
show real drivers. I also made the raw export deliberately messy so the cleaning code is real.

**How did you validate the risk model? Any leakage?**
I split by time: trained on bugs filed before 2012 and tested on 2012 to mid-2013, which is how it
would be used. I only used signals known within 48 hours. I removed watchers and votes because they grow
while a bug stays open, which would give the model the answer. My first version, without the early
signals, only reached AUC 0.59. Adding patch-in-48-hours, reporter history and module backlog
took it to 0.77. I dropped bugs filed in the last 180 days from training, because they hadn't had 30 days
to prove themselves.

**Why do Critical bugs have a lower risk coefficient but a worse p90?**
They measure different things. The model asks whether a bug will take more than 30 days, and most
Criticals are fixed quickly. The p90 looks at the slowest 10%, and the Criticals that
miss the fast path wait longer than anything else. That's why I'd add an SLA alert on Criticals older
than 30 days rather than just trusting triage.

**How did you pick 16 themes?**
I ran a silhouette sweep from 8 to 24. Silhouette keeps rising slowly, which is normal for text,
so it doesn't give a clear peak. I chose 16 as the point where clusters stopped splitting into
near-duplicates, then read each one and named it from its top terms. One theme is a catch-all
(27% of defects). I'd say that's a limitation, and that the fix is better text or labelled
components.

**What would you do with Dell's data first?**
Point the REST fetcher at their Jira, check that the severity mapping matches their scheme, add
their real escalation system as the escalations table, then validate the three KPIs that
leadership already reports by hand against my SQL views before showing anything new.

## Honest limitations (say them before they're found)
- Data ends in December 2013. The pipeline is current, but the data is historical.
- Components are known for only 11% of bugs in the dump (the API returns all of them).
- Escalations are simulated.
- One theme is a catch-all.
- Some release dates are estimated (marked `estimated` in `releases.release_date_source`).

## Resume bullets (all true)
- Built EscalationIQ, a defect-quality analytics pipeline on 19K real Apache Jira bugs:
  Python/pandas cleaning (UTC normalisation, severity mapping, duplicate and release-date fixes),
  a PostgreSQL schema with SQL KPI views (MTTR median/p90, backlog aging, reopen and escape rate),
  and a Power BI dashboard.
- Found that mean MTTR was 7x the median, and traced the slow tail to MapReduce (30% of
  year-old backlog, p90 doubled to 204 days in 2013) and to Critical bugs (p90 149 days vs 61 for Blockers).
- Grouped defects into 16 root-cause themes with TF-IDF + KMeans, and built an explainable
  logistic-regression risk score (AUC 0.77 on a time-based split, 82% precision in the top decile).

Only add the Power BI line once you have built the .pbix yourself.
