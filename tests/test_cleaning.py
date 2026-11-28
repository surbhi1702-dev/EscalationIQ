import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from escalationiq.clean import normalize_severity, to_utc, build_releases, DQLog  # noqa: E402
from escalationiq.escalations import _parse_local  # noqa: E402


@pytest.mark.parametrize("label,expected", [
    ("Blocker", "S1 Blocker"), (" sev-1 ", "S1 Blocker"), ("Urgent", "S1 Blocker"),
    ("Critical", "S2 Critical"), ("crit ", "S2 Critical"), ("HIGH", "S2 Critical"), ("P1", "S2 Critical"),
    ("Major", "S3 Major"), ("Normal", "S3 Major"), ("P2", "S3 Major"),
    ("minor", "S4 Minor"), ("Low", "S4 Minor"), ("Trivial", "S5 Trivial"),
    ("banana", None), (None, None),
])
def test_normalize_severity(label, expected):
    assert normalize_severity(label) == expected


def test_dump_timestamps_shift_from_utc_plus_8():
    s = pd.Series(["2010-02-17 09:47:45.081"])   # stored naive at UTC+8
    out = to_utc(s, "ortu_jira_social_repository_dump")
    assert out.iloc[0] == pd.Timestamp("2010-02-17 01:47:45.081", tz="UTC")


def test_api_timestamps_keep_their_offset():
    out = to_utc(pd.Series(["2010-02-16T17:47:45.081-0800"]), "jira_rest_api")
    assert out.iloc[0] == pd.Timestamp("2010-02-17 01:47:45.081", tz="UTC")


@pytest.mark.parametrize("raw,expected", [
    ("2012-05-03T14:22:11+05:30", "2012-05-03 08:52:11"),
    ("03/05/2012 14:22 APAC", "2012-05-03 08:52:00"),
    ("2012-05-03T08:52:11Z", "2012-05-03 08:52:11"),
    ("06/11/2011 01:30 AMER", "2011-11-06 06:30:00"),   # ambiguous DST hour -> first occurrence (CDT)
])
def test_escalation_timestamp_formats(raw, expected):
    assert _parse_local(raw) == pd.Timestamp(expected, tz="UTC")


def test_release_dates_from_another_project_are_not_trusted():
    # Hive 0.10.0 linked to a JBoss row: its date must not be used
    ver = pd.DataFrame({"project": [None, "HADOOP"], "version_id": ["1", "2"],
                        "version_name": ["0.10.0", "0.21.0"],
                        "release_date": pd.to_datetime(["2014-01-15", "2010-08-23"]).tz_localize("UTC"),
                        "released": ["True", "True"]})
    iss = pd.DataFrame({"issue_key": ["HIVE-1", "HDFS-1"], "project": ["HIVE", "HDFS"],
                        "is_fixed": [False, False], "resolved_at": pd.NaT})
    links = pd.DataFrame({"issue_key": ["HIVE-1", "HDFS-1"], "version_id": ["1", "2"],
                          "version_name": ["0.10.0", "0.21.0"], "kind": ["affects", "affects"]})
    _, rel = build_releases(links, ver, iss, DQLog())
    rel = rel.set_index("project")
    assert rel.loc["HIVE", "release_date_source"] == "unknown" and pd.isna(rel.loc["HIVE", "release_date"])
    assert rel.loc["HDFS", "release_date_source"] == "train"   # HDFS ships with Hadoop Common
