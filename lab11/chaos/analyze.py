import glob, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
for path in sorted(glob.glob(f"{HERE}/results/*.json")):
    d = json.load(open(path))
    rows = [l.split("\t") for l in open(path[:-4] + "tsv").read().splitlines()]
    rows = [(float(r[0]) - d["fault"], r[1], int(r[2]), float(r[3])) for r in rows]
    limit = 88 if "zone" in path else 1e9
    first = {}
    for t, e in d["events"]:
        if t > 0:
            first.setdefault(e, t)
    print("\n" + os.path.basename(path)[:-5], "| sync", d["sync_before"], "| primary after az%s" % d["primary_after"],
          "| old primary", d.get("old_primary_isolated"), "| acked", d["acked"], "lost", d["lost"], "| rows", list(d["rows"].values()))
    print("  events:", "; ".join(f"{t} {e}" for t, e in d["events"] if e != "asg launch frontend az1"))
    for kind in ("web", "read", "order"):
        k = [r for r in rows if r[1] == kind]
        bad = [r for r in k if r[2] not in (200, 201)]
        inc = [r for r in bad if 0 <= r[0] + r[3] and r[0] < limit]
        slow = [r for r in k if r[2] in (200, 201) and r[3] > 1 and 0 <= r[0] < limit]
        after = [r for r in bad if r[0] >= limit]
        last = max((r[0] for r in inc), default=0)
        window = [r for r in k if 0 <= r[0] <= last]
        print(f"  {kind:5} total {len(k)} failed {len(bad)} last_failed_start {last:.1f}s share_in_window "
              f"{100*len(inc)/max(1,len(window)):.0f}% slow_ok(>1s) {len(slow)} last_slow {max((r[0] for r in slow), default=0):.1f} "
              f"max_lat {max(r[3] for r in k):.1f} failed_after_restore {len(after)}")
