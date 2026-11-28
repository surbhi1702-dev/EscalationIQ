"""Explainable at-risk score for defects (logistic regression).

Question it answers: "At triage, how likely is this defect to become a problem fix?"
Label (1 = problem): NOT fixed within 30 days of creation, OR reopened after a fix.

Only features known on the day the bug is filed are used: initial severity, module,
whether it was reported against a shipped version, whether the report has a stack
trace, report length, and root-cause theme. Watchers and votes are left out on
purpose: they pile up while a bug stays open, so they would leak the answer.

Censoring: a bug filed last week cannot have been open for 30 days yet, so training
only uses defects filed at least 180 days before the snapshot.
Split: by time (train on defects filed before 2012, test on 2012 to mid-2013), which
is how the model would be used: trained on the past, scored on new defects.

Each coefficient reads as an odds ratio: "an S1 blocker has 0.6x the odds of a slow
fix compared with an S3 major", which a QA lead can check against intuition.
"""
import json
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score, average_precision_score, brier_score_loss
from . import config

SEV_WEIGHT = {"S1 Blocker": 1.0, "S2 Critical": 0.8, "S3 Major": 0.5, "S4 Minor": 0.3, "S5 Trivial": 0.1,
              "Unknown": 0.5}
TRAIN_END = "2012-01-01"


def features(df, themes):
    X = pd.DataFrame(index=df.index)
    for s in ["S1 Blocker", "S2 Critical", "S4 Minor", "S5 Trivial"]:       # reference level: S3 Major
        X[f"sev_{s}"] = (df.severity_initial == s).astype(int)
    for m in ["Hadoop Common", "HDFS", "MapReduce", "Hive"]:                 # reference level: HBase
        X[f"mod_{m}"] = (df.module == m).astype(int)
    X["Reported against a shipped version"] = (df.found_in_field == True).astype(int)   # noqa: E712
    X["Release origin unknown"] = df.found_in_field.isna().astype(int)
    X["Has stack trace"] = df.has_stack_trace.astype(int)
    X["Patch posted within 48 h"] = df.patch_48h.astype(int)
    X["Reporter's prior bugs (log, standardised)"] = (np.log1p(df.reporter_prior) - 2.0) / 1.5
    X["Module open backlog when filed (log, standardised)"] = (np.log1p(df.backlog_at_open) - 6.0) / 1.0
    X["Long report (log chars, standardised)"] = (np.log1p(df.desc_len) - 5.5) / 1.5
    lab = themes.set_index("theme_id").theme_label
    ref = themes.sort_values("n_defects").theme_id.iloc[-1]                  # reference: largest theme
    for t in themes.theme_id:
        if t != ref:
            X[f"theme_{lab[t]}"] = (df.theme_id == t).astype(int)
    return X, lab[ref]


CONTINUOUS_TEXT = {  # (text when the value is high, text when it is low)
    "Long report (log chars, standardised)": ("Long, complex report", "Very short report"),
    "Reporter's prior bugs (log, standardised)": ("Prolific reporter", "Reporter has filed few bugs before"),
    "Module open backlog when filed (log, standardised)": ("Module backlog was high when filed",
                                                            "Module backlog was low when filed"),
}


def reason_text(feature, x):
    if feature in CONTINUOUS_TEXT:
        return CONTINUOUS_TEXT[feature][0 if x > 0 else 1]
    for pre, nice in (("sev_", "Severity at triage: "), ("mod_", "Module: "), ("theme_", "Theme: ")):
        if feature.startswith(pre):
            return nice + feature[len(pre):]
    return feature if x > 0 else "Not: " + feature


def add_early_signals(d):
    """Signals that exist within the first 48 hours, computed only from the past."""
    st = pd.read_csv(config.DATA_CLEAN / "status_changes.csv", parse_dates=["changed_at"])
    first_patch = st[st.to_status == "Patch Available"].groupby("issue_key").changed_at.min()
    d = d.copy()
    d["patch_48h"] = (d.issue_key.map(first_patch) - d.created_at) <= pd.Timedelta(hours=48)
    d = d.sort_values("created_at")
    d["reporter_prior"] = d.groupby("reporter").cumcount()          # bugs this reporter filed before
    # open backlog in the module at the moment the bug was filed
    backlog = []
    for m, g in d.groupby("module"):
        opened = g.created_at.sort_values().to_numpy()
        closed = np.sort(g.resolved_at.dropna().to_numpy())
        n_open = np.searchsorted(opened, g.created_at.to_numpy(), side="left")
        n_closed = np.searchsorted(closed, g.created_at.to_numpy(), side="left")
        backlog.append(pd.Series(n_open - n_closed, index=g.index))
    d["backlog_at_open"] = pd.concat(backlog).clip(lower=0)
    return d


def run():
    iss = pd.read_csv(config.DATA_CLEAN / "issues.csv", parse_dates=["created_at", "resolved_at"])
    themes = pd.read_csv(config.DATA_CLEAN / "root_cause_themes.csv")
    it = pd.read_csv(config.DATA_CLEAN / "issue_themes.csv")
    d = iss.merge(it, on="issue_key")                       # valid defects only (themes built on them)
    d = add_early_signals(d)
    snap = pd.Timestamp(config.SNAPSHOT_DATE, tz="UTC")
    age = (snap - d.created_at).dt.days

    d["y"] = (~(d.is_fixed & (d.ttr_days <= 30)) | d.is_reopened).astype(int)
    train_pool = d[(age >= 180) & d.resolution_category.isin(["Fixed", "Unresolved"])]
    tr = train_pool[train_pool.created_at < pd.Timestamp(TRAIN_END, tz="UTC")]
    te = train_pool[train_pool.created_at >= pd.Timestamp(TRAIN_END, tz="UTC")]
    Xtr, ref_theme = features(tr, themes)
    Xte, _ = features(te, themes)
    model = LogisticRegression(C=1.0, max_iter=2000).fit(Xtr, tr.y)
    p = model.predict_proba(Xte)[:, 1]
    base = te.y.mean()
    metrics = {
        "label": "not fixed within 30 days, or reopened",
        "train_rows": int(len(tr)), "test_rows": int(len(te)),
        "train_period": f"created before {TRAIN_END}", "test_period": f"created {TRAIN_END} to snapshot-180d",
        "positive_rate_train": round(float(tr.y.mean()), 3), "positive_rate_test": round(float(base), 3),
        "test_roc_auc": round(float(roc_auc_score(te.y, p)), 3),
        "test_pr_auc": round(float(average_precision_score(te.y, p)), 3),
        "test_brier": round(float(brier_score_loss(te.y, p)), 3),
        "brier_if_always_base_rate": round(float(brier_score_loss(te.y, np.full(len(te), tr.y.mean()))), 3),
        "reference_levels": {"severity": "S3 Major", "module": "HBase", "theme": ref_theme},
    }
    # precision in the top decile (how useful is a "top 10%" watch list?)
    top = te.assign(p=p).nlargest(max(1, len(te) // 10), "p")
    metrics["test_precision_top_decile"] = round(float(top.y.mean()), 3)

    # refit on all eligible data for scoring
    Xall, _ = features(train_pool, themes)
    final = LogisticRegression(C=1.0, max_iter=2000).fit(Xall, train_pool.y)
    coefs = pd.DataFrame({"feature": Xall.columns, "coefficient": final.coef_[0]})
    coefs["odds_ratio"] = np.exp(coefs.coefficient)
    coefs["reads_as"] = [
        f"{f.replace('sev_', 'Severity at triage ').replace('mod_', 'Module ').replace('theme_', 'Theme ')}: "
        f"{o:.2f}x the odds of a problem fix" for f, o in zip(coefs.feature, coefs.odds_ratio)]
    coefs = coefs.sort_values("coefficient", ascending=False)
    config.MODELS.mkdir(parents=True, exist_ok=True)
    coefs.to_csv(config.MODELS / "risk_model_coefficients.csv", index=False)
    metrics["intercept"] = round(float(final.intercept_[0]), 3)
    (config.MODELS / "risk_model_metrics.json").write_text(json.dumps(metrics, indent=2))

    # score every open defect
    op = d[~d.is_resolved].copy()
    Xo, _ = features(op, themes)
    op["risk_prob"] = final.predict_proba(Xo)[:, 1]
    op["risk_score"] = (100 * op.risk_prob * op.severity_norm.map(SEV_WEIGHT).fillna(0.5)).round(1)
    # tiers by rank, so the watch list has a fixed, reviewable size: top 10% High, next 20% Medium
    q = op.risk_score.rank(pct=True)
    op["risk_tier"] = np.select([q > 0.9, q > 0.7], ["High", "Medium"], "Low")
    contrib = Xo.to_numpy() * final.coef_[0]
    reasons = []
    for xrow, row in zip(Xo.to_numpy(), contrib):
        idx = [i for i in np.argsort(row)[::-1][:3] if row[i] > 0.05]
        reasons.append("; ".join(reason_text(Xo.columns[i], xrow[i]) for i in idx) or "No strong risk factor")
    op["top_reasons"] = reasons
    op[["issue_key", "risk_prob", "risk_score", "risk_tier", "top_reasons"]].round({"risk_prob": 4}).to_csv(
        config.DATA_CLEAN / "risk_scores.csv", index=False)
    return metrics, coefs, op


if __name__ == "__main__":
    m, c, o = run()
    print(json.dumps(m, indent=2))
    print(c[["feature", "coefficient", "odds_ratio"]].to_string())
    print(o.risk_tier.value_counts())
