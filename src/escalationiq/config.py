"""Central settings. Override the database URL with the EIQ_DB_URL environment variable."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_RAW = ROOT / "data" / "raw"
DATA_CLEAN = ROOT / "data" / "cleaned"
EXPORTS = ROOT / "exports" / "powerbi"
MODELS = ROOT / "exports" / "models"
SQL_DIR = ROOT / "sql"

DB_URL = os.environ.get("EIQ_DB_URL", "postgresql://postgres@localhost:5432/escalationiq")

# The five Apache Jira projects that make up the Hadoop platform. Each one is a "module".
PROJECTS = ["HADOOP", "HDFS", "MAPREDUCE", "HBASE", "HIVE"]
MODULE_NAMES = {
    "HADOOP": "Hadoop Common",
    "HDFS": "HDFS",
    "MAPREDUCE": "MapReduce",
    "HBASE": "HBase",
    "HIVE": "Hive",
}

# The Ortu et al. dump stores naive timestamps that are UTC+8 (checked against the
# offset-aware 'created' field in the raw Jira JSON kept for attachments; see
# scripts/check_dump_timezone.py). Jira REST API timestamps carry their own offset.
DUMP_NAIVE_UTC_OFFSET_HOURS = 8

# Snapshot date of the dataset: the latest activity in the dump. Backlog aging is
# measured against this date, not today, so the numbers stay reproducible.
SNAPSHOT_DATE = "2013-12-18"

RANDOM_SEED = 42
