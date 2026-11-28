"""Root-cause themes: TF-IDF + KMeans on defect text, ranked by escalations they drive.

Why TF-IDF and not embeddings: defect titles are short and technical ("NPE in
RegionServer when ..."), so the exact words carry the signal. TF-IDF is fast,
runs on a laptop, and every theme can be explained by its top terms.

Text = summary (weighted x2) + the first 400 characters of the description with
stack traces, code, URLs and numbers removed. Project names are stop words so
themes cut across modules instead of just re-discovering the module.
k is chosen from a silhouette sweep, then each theme is named by a human from its
top terms (THEME_LABELS). Unnamed themes fall back to their top 3 terms.
"""
import json, re
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.decomposition import TruncatedSVD
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import Normalizer
from sklearn.feature_extraction.text import TfidfVectorizer, ENGLISH_STOP_WORDS
from sklearn.metrics import silhouette_score
from . import config

DOMAIN_STOP = {"hbase", "hadoop", "hive", "hdfs", "mapreduce", "mr", "apache", "org", "java", "issue", "bug",
               "fix", "fixed", "problem", "error", "errors", "doesn", "does", "don", "isn", "use", "using", "used",
               "should", "would", "could", "need", "needs", "like", "just", "also", "trunk", "patch", "jira",
               "currently", "following", "attached", "seen", "case", "cases", "way", "make", "new", "set", "get",
               "gets", "getting", "run", "running", "time", "1", "2", "3"}
K_RANGE = range(8, 25, 2)
K_DEFAULT = 16
THEME_LABELS_FILE = config.ROOT / "src" / "escalationiq" / "theme_labels.json"


def clean_text(summary, desc):
    d = "" if pd.isna(desc) else str(desc)
    d = re.sub(r"\{code.*?\{code\}|\{noformat.*?\{noformat\}", " ", d, flags=re.S)
    d = re.sub(r"^\s*at .*$|^.*Exception.*$|^\s*\.\.\. \d+ more$", " ", d, flags=re.M)
    d = re.sub(r"https?://\S+|\b\w+\.\w+\.\w+(\.\w+)*\b|[\d_]+", " ", d)
    s = "" if pd.isna(summary) else str(summary)
    return f"{s} {s} {d[:400]}"


def build_matrix(text):
    stop = list(ENGLISH_STOP_WORDS | DOMAIN_STOP)
    vec = TfidfVectorizer(stop_words=stop, ngram_range=(1, 2), min_df=8, max_df=0.3, max_features=6000,
                          sublinear_tf=True, token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z]+\b")
    return vec, vec.fit_transform(text)


def sweep_k(X, seed=config.RANDOM_SEED, sample=6000):
    rng = np.random.default_rng(seed)
    idx = rng.choice(X.shape[0], size=min(sample, X.shape[0]), replace=False)
    out = {}
    for k in K_RANGE:
        km = KMeans(n_clusters=k, n_init=5, random_state=seed).fit(X)
        out[k] = float(silhouette_score(X[idx], km.labels_[idx], metric="cosine"))
    return out


def run(k=None):
    issues = pd.read_csv(config.DATA_CLEAN / "issues.csv")
    text = pd.read_csv(config.DATA_CLEAN / "issue_text.csv.gz")
    d = issues[~issues.is_duplicate & (issues.resolution_category != "Not a defect")][["issue_key", "module"]]
    d = d.merge(text, on="issue_key")
    docs = [clean_text(s, t) for s, t in zip(d.summary, d.description)]
    vec, X = build_matrix(docs)
    # LSA: project TF-IDF onto 100 latent topics and re-normalise. Plain KMeans on sparse
    # TF-IDF put half the defects into one vague catch-all cluster; LSA fixes that.
    lsa = make_pipeline(TruncatedSVD(n_components=100, random_state=config.RANDOM_SEED), Normalizer(copy=False))
    Z = lsa.fit_transform(X)
    sil = sweep_k(Z)
    k = k or K_DEFAULT
    km = KMeans(n_clusters=k, n_init=10, random_state=config.RANDOM_SEED).fit(Z)
    terms = np.array(vec.get_feature_names_out())
    # top terms per theme = highest mean TF-IDF weight among the theme's defects
    top = {}
    for c in range(k):
        w = np.asarray(X[km.labels_ == c].mean(axis=0)).ravel()
        top[c] = ", ".join(terms[np.argsort(w)[::-1][:10]])
    labels = json.loads(THEME_LABELS_FILE.read_text()) if THEME_LABELS_FILE.exists() else {}
    themes = pd.DataFrame({"theme_id": range(k)})
    themes["top_terms"] = themes.theme_id.map(top)
    themes["theme_label"] = [labels.get(str(c)) or " / ".join(top[c].split(", ")[:3]) for c in range(k)]
    d["theme_id"] = km.labels_
    themes["n_defects"] = themes.theme_id.map(d.theme_id.value_counts()).fillna(0).astype(int)
    themes[["theme_id", "theme_label", "top_terms", "n_defects"]].to_csv(
        config.DATA_CLEAN / "root_cause_themes.csv", index=False)
    d[["issue_key", "theme_id"]].to_csv(config.DATA_CLEAN / "issue_themes.csv", index=False)
    (config.MODELS).mkdir(parents=True, exist_ok=True)
    (config.MODELS / "root_cause_k_sweep.json").write_text(json.dumps(
        {"silhouette_cosine_by_k": sil, "chosen_k": k, "n_docs": int(X.shape[0]), "n_terms": int(X.shape[1])},
        indent=2))
    return themes, sil


if __name__ == "__main__":
    t, s = run()
    print(s)
    pd.set_option("display.max_colwidth", 120)
    print(t.to_string())
