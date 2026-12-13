"""Synthetic billing exercise; no AWS APIs or real account data."""
import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

def analyze(path):
    totals=defaultdict(lambda: defaultdict(Decimal))
    with open(path,newline="",encoding="utf-8") as source:
        for row in csv.DictReader(source):
            totals[row["day"]][(row["service"],row["usage_type"])]+=Decimal(row["cost_usd"])
    days=sorted(totals)
    if len(days)!=2:raise ValueError("exactly two days required")
    before,after=(totals[d] for d in days)
    changes=[(k,after[k]-before[k]) for k in before.keys()|after.keys()]
    return sorted(changes,key=lambda row:(-row[1],row[0]))

if __name__=="__main__":
    print("SYNTHETIC DATA — NOT AN AWS BILL")
    for (service,usage),delta in analyze(Path(__file__).with_name("billing.csv")):
        print(f"{service} | {usage} | USD {delta:+.2f}")
