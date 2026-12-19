"""Compute task time and elapsed span from the two published Harbor trial CSVs."""
from pathlib import Path
from datetime import datetime
import csv
import sys

def measure(path):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        rows=list(csv.DictReader(stream))
    spans=[(datetime.fromisoformat(r["started_at"]),datetime.fromisoformat(r["finished_at"])) for r in rows]
    if not all(a<b for a,b in spans):
        raise ValueError("Check start and end timestamps")
    summed=sum((b-a).total_seconds() for a,b in spans)/3600
    elapsed=(max(b for _,b in spans)-min(a for a,_ in spans)).total_seconds()/3600
    current=peak=0
    for _,change in sorted(event for a,b in spans for event in [(a,1),(b,-1)]):
        current+=change
        peak=max(peak,current)
    print(f"{path.name}: {len(rows)} jobs, {summed:.2f} summed task hours, {elapsed:.2f} elapsed hours, peak concurrency {peak}")
    return {r["job"] for r in rows},summed

if __name__=="__main__":
    audit=Path(sys.argv[1])
    successes,_=measure(audit/"oracle-verified.csv")
    attempted,hours=measure(audit/"oracle-attempts.csv")
    if not (len(successes)==100 and len(attempted)==103 and successes<=attempted):
        raise ValueError("Use the earlier 100-level archive")
    if len(sys.argv)>2:
        rate=float(sys.argv[2])
        if rate<0:
            raise ValueError("Expected nonnegative hourly rate")
        print(f"Illustrative compute cost at USD {rate:.2f} per task hour: USD {hours*rate:.2f}")
