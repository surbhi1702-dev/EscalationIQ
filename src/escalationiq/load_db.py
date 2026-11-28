"""Create the eiq schema in PostgreSQL, load the cleaned CSVs with COPY, and build the KPI views."""
import io
import pandas as pd
import psycopg2
from . import config

TABLES = [  # (table, csv file) in foreign-key order
    ("issues", "issues.csv"),
    ("status_changes", "status_changes.csv"),
    ("releases", "releases.csv"),
    ("issue_versions", "issue_versions.csv"),
    ("customers", "customers_SIMULATED.csv"),
    ("escalations", "escalations_SIMULATED.csv"),
]


def copy_df(cur, table, df):
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False, na_rep="\\N")
    buf.seek(0)
    cur.copy_expert(f"COPY eiq.{table} ({','.join(df.columns)}) FROM STDIN WITH (FORMAT csv, NULL '\\N')", buf)


def load(conn=None):
    conn = conn or psycopg2.connect(config.DB_URL)
    with conn.cursor() as cur:
        cur.execute((config.SQL_DIR / "01_schema.sql").read_text())
        cur.execute("INSERT INTO eiq.settings VALUES (%s)", (config.SNAPSHOT_DATE,))
        rel = pd.read_csv(config.DATA_CLEAN / "releases.csv")
        for table, f in TABLES:
            df = pd.read_csv(config.DATA_CLEAN / f, dtype=str, keep_default_na=False, na_values=[""])
            for c in ("fix_version_id", "version_id"):
                if c in df:
                    df[c] = df[c].str.replace(r"\.0$", "", regex=True)
            copy_df(cur, table, df)
        cur.execute((config.SQL_DIR / "02_kpi_views.sql").read_text())
    conn.commit()
    return conn


def load_model_outputs(conn=None):
    """Load root-cause themes and risk scores (produced after the base load)."""
    conn = conn or psycopg2.connect(config.DB_URL)
    with conn.cursor() as cur:
        cur.execute("TRUNCATE eiq.risk_scores, eiq.issue_themes, eiq.root_cause_themes")
        for table, f in [("root_cause_themes", "root_cause_themes.csv"), ("issue_themes", "issue_themes.csv"),
                         ("risk_scores", "risk_scores.csv")]:
            df = pd.read_csv(config.DATA_CLEAN / f, dtype=str, keep_default_na=False, na_values=[""])
            copy_df(cur, table, df)
        cur.execute((config.SQL_DIR / "03_model_views.sql").read_text())
    conn.commit()
    return conn


if __name__ == "__main__":
    c = load()
    print(pd.read_sql("SELECT * FROM eiq.v_kpi_overview ORDER BY defects DESC", c).to_string())
