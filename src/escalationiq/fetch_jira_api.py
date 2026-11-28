"""Pull live defects from the public Apache Jira REST API into the common raw layout.

Run this on your own laptop (issues.apache.org was not reachable from the build
environment, so the committed data comes from extract_dump.py instead). Output
files are identical in layout, so clean.py does not care which source you used.

  python -m escalationiq.fetch_jira_api --projects HADOOP HDFS MAPREDUCE HBASE HIVE --since 2019-01-01

No login is needed for public projects. The script pages through /rest/api/2/search
100 issues at a time with expand=changelog, sleeps between pages, and retries on
HTTP 429/5xx, so it is polite to the ASF servers.
"""
import argparse, gzip, csv, json, time
import requests
from . import config

BASE = "https://issues.apache.org/jira"
FIELDS = ("summary,description,issuetype,priority,status,resolution,created,resolutiondate,updated,"
          "votes,watches,assignee,reporter,components,versions,fixVersions,project")
CHANGELOG_FIELDS = {"status", "resolution", "priority", "Component", "Fix Version", "Version", "issuetype"}


def _get(session, url, params, tries=5):
    for i in range(tries):
        r = session.get(url, params=params, timeout=60)
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** i * 5); continue
        r.raise_for_status()
        return r.json()
    r.raise_for_status()


def fetch(projects, since, out=config.DATA_RAW, page=100, pause=1.0):
    out.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers["Accept"] = "application/json"
    jql = f"project in ({','.join(projects)}) AND created >= '{since}' ORDER BY created ASC"
    issues, changes, links, versions = [], [], [], {}
    start = 0
    while True:
        data = _get(s, f"{BASE}/rest/api/2/search",
                    {"jql": jql, "startAt": start, "maxResults": page, "fields": FIELDS, "expand": "changelog"})
        for it in data["issues"]:
            f, key = it["fields"], it["key"]
            issues.append({
                "issue_key": key, "project": f["project"]["key"], "issue_type": f["issuetype"]["name"],
                "priority": (f.get("priority") or {}).get("name"), "status": f["status"]["name"],
                "resolution": (f.get("resolution") or {}).get("name"),
                "created": f["created"], "resolved": f.get("resolutiondate"), "updated": f.get("updated"),
                "summary": f.get("summary"), "description": f.get("description"),
                "votes": (f.get("votes") or {}).get("votes"), "watchers": (f.get("watches") or {}).get("watchCount"),
                "assignee": (f.get("assignee") or {}).get("name"), "reporter": (f.get("reporter") or {}).get("name"),
                "components": "; ".join(c["name"] for c in f.get("components") or []),
            })
            for kind, fld in (("fix", "fixVersions"), ("affects", "versions")):
                for v in f.get(fld) or []:
                    links.append({"issue_key": key, "version_id": v["id"], "version_name": v["name"], "kind": kind})
                    versions[v["id"]] = {"project": f["project"]["key"], "project_name": f["project"]["name"],
                                         "version_id": v["id"],
                                         "version_name": v["name"], "release_date": v.get("releaseDate"),
                                         "released": v.get("released"), "uri": v.get("self")}
            for h in it.get("changelog", {}).get("histories", []):
                for item in h["items"]:
                    if item["field"] in CHANGELOG_FIELDS:
                        changes.append({"issue_key": key, "changed_at": h["created"], "field": item["field"],
                                        "from_value": item.get("fromString"), "to_value": item.get("toString")})
        start += len(data["issues"])
        print(f"fetched {start}/{data['total']}")
        if start >= data["total"] or not data["issues"]:
            break
        time.sleep(pause)

    def write(name, rows):
        with gzip.open(out / f"{name}.csv.gz", "wt", newline="", encoding="utf-8") as fh:
            if rows:
                w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    write("issues", issues); write("changelog", changes)
    write("issue_versions", links); write("versions", list(versions.values()))
    (out / "raw_meta.json").write_text(json.dumps({
        "source": "jira_rest_api", "source_url": BASE, "timestamps": "ISO 8601 with offset",
        "projects": projects, "since": since,
        "rows": {"issues": len(issues), "changelog": len(changes), "issue_versions": len(links),
                 "versions": len(versions)}}, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--projects", nargs="+", default=config.PROJECTS)
    ap.add_argument("--since", default="2019-01-01")
    a = ap.parse_args()
    fetch(a.projects, a.since)
