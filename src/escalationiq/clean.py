"""Clean the raw Jira export into analysis-ready tables (pandas).

Cleaning lives in Python and KPI logic lives in SQL on purpose: Python is better at
messy, row-level fixes (timezones, text, odd labels) and SQL keeps every metric
definition in one auditable place that Power BI and ReleaseGuard read directly.

Every rule that changes or drops rows is written to data/cleaned/data_quality_log.csv.
"""
import json, re
import numpy as np
import pandas as pd
from . import config

# ---------------------------------------------------------------- severity
# One mapping for every label we have seen: Jira defaults (Hadoop, HBase), the
# Cassandra-style scheme (Urgent/High/Normal/Low), and the free-text labels that
# support agents type into escalation tickets (P1, Sev-2, "crit", ...).
SEVERITY_MAP = {
    "S1 Blocker": ["blocker", "urgent", "p0", "sev0", "sev1", "s1", "showstopper", "highest"],
    "S2 Critical": ["critical", "crit", "high", "p1", "sev2", "s2"],
    "S3 Major": ["major", "normal", "medium", "med", "p2", "sev3", "s3"],
    "S4 Minor": ["minor", "low", "p3", "sev4", "s4"],
    "S5 Trivial": ["trivial", "lowest", "p4", "sev5", "s5", "cosmetic"],
}
_LOOKUP = {alias: sev for sev, aliases in SEVERITY_MAP.items() for alias in aliases}
SEVERITY_RANK = {"S1 Blocker": 1, "S2 Critical": 2, "S3 Major": 3, "S4 Minor": 4, "S5 Trivial": 5}


def normalize_severity(label):
    """'  Sev-1 ', 'P1', 'Critical' -> canonical S1..S5. Unknown -> 'S3 Major' is NOT assumed; returns None."""
    if label is None or (isinstance(label, float) and np.isnan(label)):
        return None
    key = re.sub(r"[\s\-_.]", "", str(label).strip().lower())
    return _LOOKUP.get(key)


RESOLVED_STATUSES = {"Resolved", "Closed"}
RESOLUTION_CATEGORY = {
    "Fixed": "Fixed", "Implemented": "Fixed",
    "Duplicate": "Duplicate",
    "Invalid": "Not a defect", "Not A Problem": "Not a defect", "Cannot Reproduce": "Not a defect",
    "Incomplete": "Not a defect",
    "Won't Fix": "Won't fix", "Later": "Won't fix",
}


class DQLog:
    def __init__(self):
        self.rows = []

    def add(self, table, rule, n, note=""):
        self.rows.append({"table": table, "rule": rule, "rows_affected": int(n), "note": note})

    def frame(self):
        return pd.DataFrame(self.rows)


def to_utc(series, source):
    """Parse timestamps to tz-aware UTC.

    Dump: naive values stored at a fixed UTC+8 -> subtract 8 h.
    API : ISO strings with their own offset (e.g. -0700) -> convert.
    """
    if source.startswith("ortu"):
        ts = pd.to_datetime(series, errors="coerce")
        return (ts - pd.Timedelta(hours=config.DUMP_NAIVE_UTC_OFFSET_HOURS)).dt.tz_localize("UTC")
    return pd.to_datetime(series, errors="coerce", utc=True)


def fmt_ts(df):
    """Write timestamps as ISO 8601 UTC with second precision (PostgreSQL, pandas and Power BI all read it)."""
    df = df.copy()
    for c in df.columns:
        if isinstance(df[c].dtype, pd.DatetimeTZDtype):
            df[c] = df[c].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return df


def _norm_title(s):
    s = re.sub(r"[^a-z0-9 ]", " ", str(s).lower())
    return re.sub(r"\s+", " ", s).strip()


# Hadoop Common, HDFS and MapReduce ship on one release train (same version numbers, same day).
RELEASE_TRAIN = {"HDFS": "HADOOP", "MAPREDUCE": "HADOOP"}


def build_releases(links, ver, iss, log):
    """One row per (project, version name) with a release date we can defend.

    The Ortu dump keeps ONE version row per version *name* across all five Jira instances,
    so Hive's "0.10.0" can point at a JBoss row dated 2014-01-15. A release date is used
    only when it belongs to the same project, in this order:
      1. 'jira'      : a version row owned by this project
      2. 'train'     : HDFS / MapReduce versions take the Hadoop Common date of the same name
      3. 'estimated' : latest resolution among this project's fixed defects in that version
                       (needs at least 5 fixes); released = estimate is 60+ days before snapshot
    Anything else stays unknown and is left out of the escape rate.
    """
    ver = ver.drop_duplicates("version_id").copy()
    ver["released"] = ver.released.astype(str).str.lower().isin(["true", "t", "1"])
    names = ver.set_index("version_id").version_name.to_dict()
    links = links.copy()
    if "version_name" not in links or links.version_name.isna().all():
        links["version_name"] = links.version_id.map(names)
    links["version_name"] = links.version_name.fillna(links.version_id.map(names))
    links = links.merge(iss[["issue_key", "project"]], on="issue_key")
    owned = ver[ver.project.notna()].sort_values("release_date").drop_duplicates(["project", "version_name"])
    owned = owned.set_index(["project", "version_name"])
    pairs = links[["project", "version_name"]].dropna().drop_duplicates()
    fixed = links[links.kind == "fix"].merge(iss[["issue_key", "is_fixed", "resolved_at"]], on="issue_key")
    fixed = fixed[fixed.is_fixed].groupby(["project", "version_name"]).resolved_at.agg(["max", "size"])
    snap = pd.Timestamp(config.SNAPSHOT_DATE, tz="UTC")
    rows = []
    for p, v in pairs.itertuples(index=False):
        date, released, source, vid = pd.NaT, False, "unknown", None
        for owner, src in ((p, "jira"), (RELEASE_TRAIN.get(p), "train")):
            if owner and (owner, v) in owned.index and pd.notna(owned.loc[(owner, v), "release_date"]):
                r = owned.loc[(owner, v)]
                date, released, source, vid = r.release_date, bool(r.released), src, r.version_id
                break
        if source == "unknown" and (p, v) in fixed.index and fixed.loc[(p, v), "size"] >= 5:
            date = fixed.loc[(p, v), "max"].normalize()
            released, source = bool(date <= snap - pd.Timedelta(days=60)), "estimated"
        if source == "unknown" and (p, v) in owned.index:
            released = bool(owned.loc[(p, v), "released"])
        rows.append({"project": p, "module": config.MODULE_NAMES[p], "version_name": v, "version_id": vid,
                     "release_date": date, "released": released, "release_date_source": source})
    rel = pd.DataFrame(rows).sort_values(["project", "release_date"])
    for src, n in rel.release_date_source.value_counts().items():
        log.add("releases", f"release date source = {src}", n)
    # dates from the dump that would have been wrong (another project's row)
    foreign = links.merge(ver[["version_id", "project"]].rename(columns={"project": "owner"}), on="version_id",
                          how="left")
    log.add("issue_versions", "version link points at another project's version row (date not trusted)",
            (foreign.owner != foreign.project).sum(), "dump stores one version row per name across instances")
    links = links.drop(columns=["version_id"]).merge(rel, on=["project", "version_name"], how="left")
    return links, rel


def clean(raw_dir=config.DATA_RAW, out_dir=config.DATA_CLEAN):
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = json.loads((raw_dir / "raw_meta.json").read_text())
    src = meta["source"]
    log = DQLog()

    iss = pd.read_csv(raw_dir / "issues.csv.gz", dtype=str, keep_default_na=False, na_values=[""])
    chg = pd.read_csv(raw_dir / "changelog.csv.gz", dtype=str, keep_default_na=False, na_values=[""])
    links = pd.read_csv(raw_dir / "issue_versions.csv.gz", dtype=str)
    ver = pd.read_csv(raw_dir / "versions.csv.gz", dtype=str)
    log.add("issues", "raw rows loaded", len(iss), f"source={src}")

    # ---- 1. keep defects only, inside the chosen projects
    n0 = len(iss)
    iss = iss[(iss.issue_type == "Bug") & iss.project.isin(config.PROJECTS)].copy()
    log.add("issues", "kept issue_type = Bug", len(iss), f"dropped {n0 - len(iss)} non-bug issues")

    # ---- 2. exact duplicate keys (same issue exported twice): keep latest updated
    dups = iss.duplicated("issue_key", keep=False).sum()
    iss = iss.sort_values("updated").drop_duplicates("issue_key", keep="last")
    log.add("issues", "exact duplicate issue_key removed", dups)

    # ---- 3. timezones -> UTC
    for c in ("created", "resolved", "updated"):
        iss[c + "_at"] = to_utc(iss[c], src)
    log.add("issues", f"timestamps converted to UTC ({meta['timestamps']})", len(iss))
    chg["changed_at"] = to_utc(chg["changed_at"], src)
    # Jira release dates are calendar dates (no time). Keep the date as written, do not shift it.
    ver["release_date"] = pd.to_datetime(ver["release_date"].str.slice(0, 10), errors="coerce").dt.tz_localize("UTC")

    # changelog rows with placeholder epoch dates (1970-01-01) are unusable
    bad_epoch = chg.changed_at < pd.Timestamp("1990-01-01", tz="UTC")
    log.add("changelog", "dropped placeholder epoch timestamps (1970-01-01)", bad_epoch.sum())
    chg = chg[~bad_epoch & chg.issue_key.isin(iss.issue_key)].copy()

    # ---- 4. severity: current label and the label at triage (before any re-prioritisation)
    iss["priority_raw"] = iss["priority"]
    iss["severity_norm"] = iss["priority"].map(normalize_severity)
    unmapped = iss.severity_norm.isna().sum()
    iss["severity_norm"] = iss["severity_norm"].fillna("Unknown")
    log.add("issues", "severity normalised to S1..S5", len(iss), f"{unmapped} unmapped -> 'Unknown'")
    pri = chg[chg.field == "priority"].sort_values("changed_at")
    first_pri = pri.groupby("issue_key").from_value.first()
    iss["priority_initial"] = iss.issue_key.map(first_pri).fillna(iss.priority)
    iss["severity_initial"] = iss.priority_initial.map(normalize_severity).fillna("Unknown")
    log.add("issues", "priority changed after triage (initial severity kept separately)",
            (iss.priority_initial != iss.priority).sum())
    iss["severity_rank"] = iss.severity_norm.map(SEVERITY_RANK)
    iss["is_critical"] = iss.severity_rank <= 2

    # ---- 5. status history (+ a synthetic 'created -> Open' row so stage durations start at creation)
    st = chg[chg.field == "status"][["issue_key", "changed_at", "from_value", "to_value"]]
    st = st.rename(columns={"from_value": "from_status", "to_value": "to_status"})
    early = st.merge(iss[["issue_key", "created_at"]], on="issue_key")
    early = early.changed_at < early.created_at - pd.Timedelta(minutes=5)
    log.add("status_changes", "transition before issue creation (kept, flagged)", early.sum())
    first = iss[["issue_key", "created_at"]].rename(columns={"created_at": "changed_at"})
    first["from_status"], first["to_status"], first["is_synthetic"] = None, "Open", True
    st["is_synthetic"] = False
    st = pd.concat([first, st], ignore_index=True).sort_values(["issue_key", "changed_at", "is_synthetic"],
                                                                ascending=[True, True, False])
    st["seq"] = st.groupby("issue_key").cumcount() + 1
    st["next_changed_at"] = st.groupby("issue_key").changed_at.shift(-1)

    reopen = st.from_status.isin(RESOLVED_STATUSES) & ~st.to_status.isin(RESOLVED_STATUSES)
    st["is_reopen"] = reopen
    iss["reopen_count"] = iss.issue_key.map(st[reopen].groupby("issue_key").size()).fillna(0).astype(int)
    iss["is_reopened"] = iss.reopen_count > 0

    # ---- 6. resolution date: fill from the changelog when the field is empty but the issue is closed
    last_res = st[st.to_status.isin(RESOLVED_STATUSES)].groupby("issue_key").changed_at.max()
    is_res_status = iss.status.isin(RESOLVED_STATUSES)
    missing = is_res_status & iss.resolved_at.isna()
    iss.loc[missing, "resolved_at"] = iss.loc[missing, "issue_key"].map(last_res)
    log.add("issues", "resolved_at missing on a closed issue -> filled from last Resolved/Closed transition",
            missing.sum())
    still = is_res_status & iss.resolved_at.isna()
    iss.loc[still, "resolved_at"] = iss.loc[still, "updated_at"]
    log.add("issues", "resolved_at still missing -> fell back to updated_at", still.sum())
    neg = iss.resolved_at < iss.created_at
    iss.loc[neg, "resolved_at"] = pd.NaT
    log.add("issues", "resolved_at earlier than created_at -> set to null", neg.sum())
    stale = ~is_res_status & iss.resolved_at.notna()
    iss.loc[stale, "resolved_at"] = pd.NaT
    log.add("issues", "resolved_at present on an open/reopened issue -> cleared", stale.sum())

    iss["resolution"] = iss.resolution.where(is_res_status)
    iss["resolution_category"] = iss.resolution.map(RESOLUTION_CATEGORY)
    iss.loc[is_res_status & iss.resolution_category.isna(), "resolution_category"] = "Other"
    iss.loc[~is_res_status, "resolution_category"] = "Unresolved"
    iss["is_resolved"] = is_res_status
    iss["is_fixed"] = iss.resolution_category == "Fixed"
    iss["is_duplicate"] = iss.resolution_category == "Duplicate"
    log.add("issues", "closed as Duplicate (excluded from defect KPIs)", iss.is_duplicate.sum())
    iss["ttr_days"] = np.where(iss.is_fixed, (iss.resolved_at - iss.created_at).dt.total_seconds() / 86400, np.nan)
    iss["status_category"] = np.select(
        [is_res_status, iss.status.isin(["In Progress", "Patch Available"])], ["Done", "In Progress"], "To Do")

    # ---- 7. near-duplicates Jira never marked: same module, same normalised title, within 30 days
    iss["title_norm"] = iss.summary.map(_norm_title)
    g = iss[~iss.is_duplicate].sort_values("created_at")
    g = g[g.title_norm.str.len() >= 15]
    prev = g.groupby(["project", "title_norm"]).created_at.shift(1)
    near = g.index[(g.created_at - prev) <= pd.Timedelta(days=30)]
    iss["possible_duplicate"] = iss.index.isin(near)
    log.add("issues", "possible duplicate (same title, same module, <=30 days apart; flagged, not dropped)",
            len(near))

    # ---- 8. versions: trustworthy release dates, fix version, affected version, escaped-to-field flag
    links, rel = build_releases(links, ver, iss, log)
    links = links.merge(iss[["issue_key", "created_at"]], on="issue_key")

    fix = links[links.kind == "fix"].sort_values(["issue_key", "release_date", "version_name"], na_position="last")
    fix1 = fix.groupby("issue_key").first()
    iss["fix_version"] = iss.issue_key.map(fix1.version_name)
    iss["fix_version_id"] = iss.issue_key.map(fix1.version_id)
    iss["fix_release_date"] = iss.issue_key.map(fix1.release_date)
    iss["fix_version_count"] = iss.issue_key.map(fix.groupby("issue_key").size()).fillna(0).astype(int)

    aff = links[links.kind == "affects"].copy()
    aff["shipped_before_report"] = aff.released & aff.release_date.notna() & (aff.release_date <= aff.created_at)
    aff["dated"] = aff.release_date.notna()
    agg = aff.groupby("issue_key").agg(any_shipped=("shipped_before_report", "any"), any_dated=("dated", "any"))
    iss["affects_version"] = iss.issue_key.map(
        aff.sort_values("release_date", na_position="last").groupby("issue_key").version_name.first())
    iss["found_in_field"] = iss.issue_key.map(
        agg.apply(lambda r: True if r.any_shipped else (False if r.any_dated else None), axis=1))
    log.add("issues", "escape status known (affects version with a release date)", iss.found_in_field.notna().sum(),
            "True = reported against an already-shipped version")

    # ---- 9. component: latest value from the changelog (the dump has no creation-time components)
    if iss.components.isna().all():
        comp = chg[chg.field == "Component"].sort_values("changed_at")
        comp = comp[comp.to_value.notna()].groupby("issue_key").to_value.last()
        iss["component"] = iss.issue_key.map(comp)
    else:
        iss["component"] = iss.components.str.split("; ").str[0]
    iss["component"] = iss.component.fillna("Unspecified")
    log.add("issues", "component unknown -> 'Unspecified'", (iss.component == "Unspecified").sum())

    iss["module"] = iss.project.map(config.MODULE_NAMES)
    iss["votes"] = pd.to_numeric(iss.votes, errors="coerce").fillna(0).astype(int)
    iss["watchers"] = pd.to_numeric(iss.watchers, errors="coerce").fillna(0).astype(int)
    desc = iss.description.fillna("")
    iss["desc_len"] = desc.str.len()
    iss["has_stack_trace"] = desc.str.contains(r"Exception|\tat [a-z]+\.|Caused by:", regex=True)
    iss["has_patch_attached"] = iss.issue_key.isin(st[st.to_status == "Patch Available"].issue_key)

    # ------------------------------------------------------------- write
    cols = ["issue_key", "project", "module", "component", "issue_type", "summary", "priority_raw",
            "priority_initial", "severity_norm", "severity_initial", "severity_rank", "is_critical", "status",
            "status_category", "resolution", "resolution_category", "is_resolved", "is_fixed", "is_duplicate",
            "possible_duplicate", "created_at", "resolved_at", "updated_at", "ttr_days", "reopen_count",
            "is_reopened", "affects_version", "fix_version", "fix_version_id", "fix_release_date",
            "fix_version_count", "found_in_field", "votes", "watchers", "assignee", "reporter", "desc_len",
            "has_stack_trace", "has_patch_attached"]
    issues = iss[cols].sort_values("created_at").reset_index(drop=True)
    fmt_ts(issues).to_csv(out_dir / "issues.csv", index=False)
    iss[["issue_key", "summary", "description"]].assign(
        description=iss.description.fillna("").str.slice(0, 3000)).to_csv(out_dir / "issue_text.csv.gz", index=False)
    st = st[st.issue_key.isin(issues.issue_key)]
    fmt_ts(st[["issue_key", "seq", "changed_at", "next_changed_at", "from_status", "to_status", "is_synthetic",
        "is_reopen"]]).to_csv(out_dir / "status_changes.csv", index=False)
    fmt_ts(rel).to_csv(out_dir / "releases.csv", index=False)
    links[["issue_key", "project", "version_name", "version_id", "kind"]].drop_duplicates(
        ["issue_key", "version_name", "kind"]).to_csv(out_dir / "issue_versions.csv", index=False)
    log.add("issues", "final defect rows", len(issues))
    log.frame().to_csv(out_dir / "data_quality_log.csv", index=False)
    return issues, st, log.frame()


if __name__ == "__main__":
    i, s, l = clean()
    print(l.to_string())
