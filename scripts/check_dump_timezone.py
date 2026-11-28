"""Compare the dump's naive attachment timestamps with the ISO offset timestamps inside the raw Jira JSON."""
import re, sys, json, collections, datetime as dt
pat = re.compile(r"^INSERT INTO jira_issue_attachment \(.*?\) VALUES \(\d+, '([^']*)', '([^']*)', .*?'\\x([0-9a-f]+)'")
c = collections.Counter(); hosts = collections.Counter()
with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
    for line in f:
        if not line.startswith("INSERT INTO jira_issue_attachment"): continue
        m = pat.match(line)
        if not m: continue
        uri, naive, hx = m.groups()
        try:
            j = json.loads(bytes.fromhex(hx).decode("utf-8", "replace"))
            created = dt.datetime.strptime(j["created"], "%Y-%m-%dT%H:%M:%S.%f%z")
            nv = dt.datetime.strptime(naive[:19], "%Y-%m-%d %H:%M:%S")
        except Exception: continue
        host = uri.split("/")[2]
        diff_naive_vs_utc = round((nv - created.astimezone(dt.timezone.utc).replace(tzinfo=None)).total_seconds()/3600, 1)
        c[(host, created.strftime("%z"), diff_naive_vs_utc)] += 1
for k, v in c.most_common(25): print(v, k)
