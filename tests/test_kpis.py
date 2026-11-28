"""Checks against the loaded database. Skipped when PostgreSQL is not available."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
psycopg2 = pytest.importorskip("psycopg2")
from escalationiq import config  # noqa: E402


@pytest.fixture(scope="module")
def cur():
    try:
        conn = psycopg2.connect(config.DB_URL, connect_timeout=3)
    except Exception:
        pytest.skip("PostgreSQL not reachable")
    with conn.cursor() as c:
        c.execute("SELECT to_regclass('eiq.v_kpi_overview')")
        if c.fetchone()[0] is None:
            pytest.skip("run the pipeline first")
        yield c


def one(cur, sql):
    cur.execute(sql)
    return cur.fetchone()


def test_p90_is_at_least_median(cur):
    cur.execute("SELECT module FROM eiq.v_kpi_overview WHERE mttr_p90_days < mttr_median_days")
    assert cur.fetchall() == []


def test_backlog_matches_open_defects(cur):
    a = one(cur, "SELECT count(*) FROM eiq.v_backlog_aging")[0]
    b = one(cur, "SELECT open_defects FROM eiq.v_kpi_overview WHERE module = 'All modules'")[0]
    assert a == b


def test_arrival_closure_backlog_equals_open_count(cur):
    # cumulative arrivals - closures at the last month = defects still open
    last = one(cur, """SELECT sum(open_backlog) FROM eiq.v_arrival_closure_monthly
                       WHERE month = (SELECT max(month) FROM eiq.v_arrival_closure_monthly)""")[0]
    open_now = one(cur, "SELECT count(*) FROM eiq.v_defects WHERE NOT is_resolved")[0]
    assert last == open_now


def test_rates_are_percentages(cur):
    cur.execute("""SELECT module FROM eiq.v_kpi_overview WHERE reopen_rate_pct NOT BETWEEN 0 AND 100
                   OR escape_rate_pct NOT BETWEEN 0 AND 100 OR critical_share_pct NOT BETWEEN 0 AND 100""")
    assert cur.fetchall() == []


def test_every_escalation_links_to_a_real_defect(cur):
    assert one(cur, """SELECT count(*) FROM eiq.escalations e
                       LEFT JOIN eiq.issues i USING (issue_key) WHERE i.issue_key IS NULL""")[0] == 0


def test_no_escalation_opens_before_its_defect(cur):
    assert one(cur, """SELECT count(*) FROM eiq.escalations e JOIN eiq.issues i USING (issue_key)
                       WHERE e.opened_at < i.created_at""")[0] == 0


def test_top20_has_20_open_defects(cur):
    assert one(cur, "SELECT count(*) FROM eiq.v_open_risk WHERE risk_rank <= 20")[0] >= 20
