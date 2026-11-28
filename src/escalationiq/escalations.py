"""SIMULATED customer escalation tickets, linked to REAL Apache Jira defect keys.

Apache projects have no customer escalation system, so these tickets are generated.
They are clearly labelled as simulated everywhere (file names, README, dashboard).
What is real: the defect each ticket points at, and the defect's own attributes.

How tickets are generated (seeded, reproducible):
  * 40 fictional customer accounts in three tiers (Platinum / Gold / Silver).
  * Expected escalations per defect = base rate x severity weight x community-interest
    factor (real watchers and votes) x field factor (3x if the defect was reported
    against an already-shipped version, 0.3x if it was caught before release).
    Assumption: a bug many users watch or vote for is the kind of bug customers
    escalate. The count is drawn from a Poisson distribution.
  * Tickets open a few days after the defect is created and close after it is fixed.

The raw file is deliberately messy, like a real support export:
  free-text severity ('P1', 'Sev-2', 'crit ', 'HIGH'), mixed timestamp formats and
  time zones, lower-case or padded issue keys, re-submitted duplicate tickets,
  tickets that point at a mistyped key, and missing customer tiers.
clean_escalations() fixes all of it and logs every rule.
"""
import numpy as np
import pandas as pd
from . import config
from .clean import normalize_severity, fmt_ts

TIERS = {"Platinum": 5, "Gold": 12, "Silver": 23}
REGIONS = {"APAC": "Asia/Kolkata", "EMEA": "Europe/Berlin", "AMER": "America/Chicago"}
SEV_WEIGHT = {"S1 Blocker": 4.0, "S2 Critical": 3.0, "S3 Major": 1.0, "S4 Minor": 0.35, "S5 Trivial": 0.1}
SEV_LABELS = {  # how support agents actually type severity
    "S1 Blocker": ["P1", "Sev-1", "SEV1", "blocker", "Urgent", "P0"],
    "S2 Critical": ["P1", "Sev-2", "critical", "crit ", "HIGH", "High"],
    "S3 Major": ["P2", "Sev-3", "major", "Normal", "medium"],
    "S4 Minor": ["P3", "Sev-4", "minor", "Low"],
    "S5 Trivial": ["P4", "trivial", "low"],
}


def customers(rng):
    rows, i = [], 1
    for tier, n in TIERS.items():
        for _ in range(n):
            region = rng.choice(list(REGIONS))
            rows.append({"customer_id": f"CUST-{i:03d}", "customer_name": f"Customer {i:03d}",
                         "customer_tier": tier, "region": region})
            i += 1
    return pd.DataFrame(rows)


def simulate(issues: pd.DataFrame, seed=config.RANDOM_SEED, base=0.045):
    rng = np.random.default_rng(seed)
    cust = customers(rng)
    snap = pd.Timestamp(config.SNAPSHOT_DATE, tz="UTC")
    d = issues[~issues.is_duplicate & (issues.resolution_category != "Not a defect")].copy()
    field = d.found_in_field.map({True: 3.0, False: 0.3}).fillna(1.0)
    interest = 1 + np.log1p(d.watchers) + 0.5 * d.votes
    lam = base * d.severity_norm.map(SEV_WEIGHT).fillna(1.0) * interest * field
    n = np.minimum(rng.poisson(lam.to_numpy()), 6)
    d = d.loc[d.index.repeat(n)].copy()
    d["n_in_issue"] = d.groupby(level=0).cumcount()
    tier_p = cust.customer_tier.map({"Platinum": 3.0, "Gold": 1.5, "Silver": 1.0})
    pick = rng.choice(len(cust), size=len(d), p=(tier_p / tier_p.sum()).to_numpy())
    d = d.reset_index(drop=True).join(cust.iloc[pick].reset_index(drop=True))

    created = pd.to_datetime(d.created_at, utc=True)
    resolved = pd.to_datetime(d.resolved_at, utc=True)
    end = resolved.fillna(snap)
    lag = pd.to_timedelta(rng.exponential(6, len(d)) + 0.05, unit="D")
    opened = created + lag
    opened = opened.where(opened < end, created + (end - created) * rng.uniform(0.05, 0.9, len(d)))
    closed = resolved + pd.to_timedelta(rng.uniform(0.1, 3, len(d)), unit="D")
    d["opened_at"], d["closed_at"] = opened, closed.where(resolved.notna())

    out = pd.DataFrame({
        "escalation_id": [f"ESC-{i:06d}" for i in range(1, len(d) + 1)],
        "issue_key": d.issue_key.to_numpy(), "customer_id": d.customer_id, "customer_tier": d.customer_tier,
        "region": d.region, "true_severity": d.severity_norm,
        "opened_at": d.opened_at, "closed_at": d.closed_at,
        "channel": rng.choice(["Portal", "Email", "Phone", "TAM"], len(d), p=[.5, .25, .15, .1]),
    })
    out["severity_label"] = [rng.choice(SEV_LABELS.get(s, ["P2"])) for s in out.true_severity]
    return make_messy(out, rng), cust


def make_messy(e, rng):
    e = e.copy()
    n = len(e)
    # timestamps: written in the customer's local time, in one of three formats
    def local_str(ts, region, k):
        if pd.isna(ts):
            return None
        t = ts.tz_convert(REGIONS[region])
        if k == 0:
            return t.isoformat(timespec="seconds")              # 2012-05-03T14:22:11+05:30
        if k == 1:
            return t.strftime("%d/%m/%Y %H:%M") + f" {region}"   # 03/05/2012 14:22 APAC
        return ts.strftime("%Y-%m-%dT%H:%M:%SZ")                # already UTC
    fmt = rng.choice(3, n, p=[.5, .3, .2])
    e["opened_at"] = [local_str(t, r, k) for t, r, k in zip(e.opened_at, e.region, fmt)]
    e["closed_at"] = [local_str(t, r, k) for t, r, k in zip(e.closed_at, e.region, fmt)]
    # keys typed by hand
    m = rng.random(n)
    e.loc[m < .06, "issue_key"] = e.loc[m < .06, "issue_key"].str.lower()
    e.loc[(m >= .06) & (m < .10), "issue_key"] = " " + e.loc[(m >= .06) & (m < .10), "issue_key"] + " "
    typo = rng.random(n) < .012
    e.loc[typo, "issue_key"] = e.loc[typo, "issue_key"].str.strip().str.upper() + "9"
    # missing tier on some rows
    e.loc[rng.random(n) < .05, "customer_tier"] = None
    # re-submitted duplicates: same customer + issue, new id, a few hours later
    dup = e.sample(frac=.04, random_state=7).copy()
    dup["escalation_id"] = [f"ESC-{i:06d}" for i in range(n + 1, n + 1 + len(dup))]
    e = pd.concat([e, dup], ignore_index=True)
    return e.drop(columns=["true_severity"]).sample(frac=1, random_state=3).reset_index(drop=True)


def _parse_local(s):
    """Parse the three timestamp formats in the support export to UTC."""
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return pd.NaT
    s = str(s).strip()
    for region, tz in REGIONS.items():
        if s.endswith(" " + region):
            return pd.Timestamp(pd.to_datetime(s[: -len(region) - 1], format="%d/%m/%Y %H:%M")).tz_localize(
                tz, ambiguous=True, nonexistent="shift_forward").tz_convert("UTC")  # DST edge: assume first occurrence
    return pd.Timestamp(s).tz_convert("UTC")


def clean_escalations(raw: pd.DataFrame, issues: pd.DataFrame, cust: pd.DataFrame):
    log = []
    e = raw.copy()
    log.append(("escalations", "raw simulated tickets", len(e), ""))
    e["issue_key"] = e.issue_key.str.strip().str.upper()
    log.append(("escalations", "issue_key trimmed and upper-cased", int((raw.issue_key != e.issue_key).sum()), ""))
    for c in ("opened_at", "closed_at"):
        e[c] = e[c].map(_parse_local)
    log.append(("escalations", "local timestamps (3 formats, 3 time zones) converted to UTC", len(e), ""))
    e["severity_norm"] = e.severity_label.map(normalize_severity).fillna("Unknown")
    log.append(("escalations", "free-text severity normalised", len(e),
                ", ".join(sorted(raw.severity_label.str.strip().unique()))))
    miss = e.customer_tier.isna()
    e["customer_tier"] = e.customer_tier.fillna(e.customer_id.map(cust.set_index("customer_id").customer_tier))
    log.append(("escalations", "missing customer_tier filled from customer master", int(miss.sum()), ""))
    orphan = ~e.issue_key.isin(issues.issue_key)
    log.append(("escalations", "ticket points at a key that does not exist -> dropped", int(orphan.sum()), ""))
    e = e[~orphan]
    e = e.sort_values("opened_at")
    gap = e.groupby(["customer_id", "issue_key"]).opened_at.diff()
    dup = gap.notna() & (gap <= pd.Timedelta(hours=48))
    log.append(("escalations", "re-submitted duplicate (same customer + defect within 48 h) -> dropped",
                int(dup.sum()), ""))
    e = e[~dup]
    e = e.merge(issues[["issue_key", "module", "created_at"]], on="issue_key")
    e["opened_at"] = e[["opened_at"]].join(pd.to_datetime(e.created_at, utc=True).rename("c")).max(axis=1)
    e["is_open"] = e.closed_at.isna()
    e["hours_to_close"] = (e.closed_at - e.opened_at).dt.total_seconds() / 3600
    e["is_simulated"] = True
    cols = ["escalation_id", "issue_key", "module", "customer_id", "customer_tier", "region", "channel",
            "severity_label", "severity_norm", "opened_at", "closed_at", "is_open", "hours_to_close", "is_simulated"]
    log.append(("escalations", "final escalation rows", len(e), ""))
    return e[cols].sort_values("opened_at").reset_index(drop=True), pd.DataFrame(
        log, columns=["table", "rule", "rows_affected", "note"])


def run():
    issues = pd.read_csv(config.DATA_CLEAN / "issues.csv")
    raw, cust = simulate(issues)
    config.DATA_RAW.mkdir(parents=True, exist_ok=True)
    raw.to_csv(config.DATA_RAW / "escalations_SIMULATED_raw.csv", index=False)
    cust.to_csv(config.DATA_CLEAN / "customers_SIMULATED.csv", index=False)
    raw = pd.read_csv(config.DATA_RAW / "escalations_SIMULATED_raw.csv")
    esc, log = clean_escalations(raw, issues, cust)
    fmt_ts(esc).to_csv(config.DATA_CLEAN / "escalations_SIMULATED.csv", index=False)
    dq = config.DATA_CLEAN / "data_quality_log.csv"
    pd.concat([pd.read_csv(dq).query("table != 'escalations'"), log]).to_csv(dq, index=False)
    return esc, log


if __name__ == "__main__":
    e, l = run()
    print(l.to_string())
    print(e.groupby("module").size(), e.severity_norm.value_counts())
