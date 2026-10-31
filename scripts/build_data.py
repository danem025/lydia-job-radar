"""Convert data/*.csv into site/data.js (loaded by site/index.html).

Usage: python3 scripts/build_data.py
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    with open(ROOT / "data" / f"{name}.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


data = {
    "vcs": load("vcs"),
    "companies": load("companies"),
}
headhunters = ROOT / "data" / "headhunters.csv"
data["headhunters"] = load("headhunters") if headhunters.exists() else []

radar = ROOT / "data" / "radar.json"
data["radar"] = json.loads(radar.read_text(encoding="utf-8")) if radar.exists() else []

hiring = ROOT / "data" / "hiring.json"
data["hiring"] = json.loads(hiring.read_text(encoding="utf-8")) if hiring.exists() else {}

out = ROOT / "site" / "data.js"
out.parent.mkdir(exist_ok=True)
out.write_text("window.RADAR_DATA = " + json.dumps(data, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
print(f"Wrote {out} ({len(data['vcs'])} VCs, {len(data['companies'])} companies)")
