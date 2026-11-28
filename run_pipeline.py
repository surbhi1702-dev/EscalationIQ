"""Run EscalationIQ end to end.

  python run_pipeline.py                 # from the committed raw data in data/raw
  python run_pipeline.py --fetch-api     # pull fresh data from issues.apache.org first
  python run_pipeline.py --dump PATH     # rebuild data/raw from the Ortu et al. dump

Needs PostgreSQL. Set EIQ_DB_URL (default postgresql://postgres@localhost:5432/escalationiq).
"""
import argparse, sys, time, warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))
warnings.filterwarnings("ignore", message=".*pandas only supports SQLAlchemy.*")

from escalationiq import (clean, escalations, load_db, root_cause, risk_model,  # noqa: E402
                          export_powerbi, findings)


def step(name, fn, *a, **k):
    t = time.time()
    out = fn(*a, **k)
    print(f"[{time.time() - t:5.1f}s] {name}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch-api", action="store_true")
    ap.add_argument("--since", default="2019-01-01")
    ap.add_argument("--dump")
    a = ap.parse_args()
    if a.fetch_api:
        from escalationiq import fetch_jira_api
        step("fetch from Jira REST API", fetch_jira_api.fetch, fetch_jira_api.config.PROJECTS, a.since)
    if a.dump:
        import psycopg2
        from escalationiq import extract_dump, config
        conn = psycopg2.connect(config.DB_URL)
        step("parse dump", extract_dump.dump_to_csv, a.dump, "/tmp/eiq_dump")
        step("load raw schema", extract_dump.load_raw_schema, "/tmp/eiq_dump", conn)
        step("export raw", extract_dump.export_raw, conn)
    step("clean defects (pandas)", clean.clean)
    step("simulate + clean escalations", escalations.run)
    step("load PostgreSQL + KPI views", load_db.load)
    step("root-cause themes (TF-IDF + KMeans)", root_cause.run)
    step("risk model (logistic regression)", risk_model.run)
    step("load model outputs", load_db.load_model_outputs)
    step("export Power BI CSVs", export_powerbi.export)
    step("compute findings", findings.run)


if __name__ == "__main__":
    main()
