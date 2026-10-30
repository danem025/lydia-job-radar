"""Discovery of Israeli health companies, VCs and headhunters via Apify (LinkedIn search, no cookies).

Usage:
  python3 scripts/discover.py probe   # tiny run, saves raw samples to data/raw/ to check the data shape
  python3 scripts/discover.py full    # real run, merges into data/companies.csv, vcs.csv, headhunters.csv

Needs APIFY_TOKEN. A budget guard stops new Apify runs once BUDGET_USD is spent.
"""
import csv
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
RAW.mkdir(parents=True, exist_ok=True)
TOKEN = os.environ.get("APIFY_TOKEN", "")
BUDGET = float(os.environ.get("BUDGET_USD", "3.0"))
ACTOR_COMPANIES = "harvestapi/linkedin-company-search"
BASE = "https://api.apify.com/v2"
spent = 0.0


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------- Apify ----------------
def apify(actor, inp, wait=1700):
    global spent
    if spent >= BUDGET:
        log(f"budget reached ({spent:.2f} USD), skipping {actor}")
        return "SKIPPED", []
    h = {"Authorization": f"Bearer {TOKEN}"}
    r = requests.post(f"{BASE}/acts/{actor.replace('/', '~')}/runs", headers=h, json=inp, timeout=60)
    if not r.ok:
        log("apify start failed", r.status_code, r.text[:300])
        return "FAILED", []
    run = r.json()["data"]
    t0 = time.time()
    s = run
    while time.time() - t0 < wait:
        s = requests.get(f"{BASE}/actor-runs/{run['id']}", headers=h, timeout=60).json()["data"]
        if s["status"] in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"):
            break
        time.sleep(8)
    spent += float(s.get("usageTotalUsd") or 0)
    items = []
    offset = 0
    while True:  # paginate dataset
        page = requests.get(f"{BASE}/datasets/{run['defaultDatasetId']}/items", headers=h,
                            params={"format": "json", "clean": "true", "offset": offset, "limit": 1000}, timeout=120).json()
        if not isinstance(page, list) or not page:
            break
        items += page
        offset += len(page)
    log(f"  {actor}: {s['status']}, {len(items)} items, total spent {spent:.3f} USD")
    return s["status"], items


# ---------------- helpers ----------------
def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def slug(url):
    m = re.search(r"/company/([^/?#]+)", url or "")
    return m.group(1).lower() if m else ""


HEALTH = re.compile(r"health|medic|clinic|patient|hospital|pharma|biotech|bio-|therap|diagnos|life ?science|surg|dental|cardio|oncolog|"
                    r"fertil|femtech|wellness|telemed|telehealth|\bivf\b|\bfda\b|genom|neuro|imaging|\bmed\b|care\b", re.I)
HEALTH_IDS = {14, 17, 12, 15, 13, 139, 124}
CITIES_YES = ["tel aviv", "ramat gan", "givatayim", "bnei brak", "bney brak", "herzliya", "petah tikva", "petach tikva", "petah tiqwa",
              "hod hasharon", "ra'anana", "raanana", "kfar saba", "kfar sava", "rosh haayin", "rosh ha'ayin", "airport city", "or yehuda",
              "yehud", "kiryat ono", "tel-aviv", "ramat hasharon", "even yehuda", "kfar shmaryahu", "savyon"]
CITIES_BORDER = ["netanya", "rehovot", "rishon", "holon", "bat yam", "lod", "ness ziona", "nes ziona", "modiin", "modi'in", "yavne", "ramla", "kadima", "hadera"]
CITIES_NO = ["haifa", "jerusalem", "beer sheva", "be'er sheva", "yokneam", "caesarea", "tiberias", "nazareth", "carmiel", "karmiel", "migdal", "eilat",
             "ashdod", "ashkelon", "kiryat", "afula", "nahariya", "safed", "or akiva", "zichron"]


def zone(text):
    t = (text or "").lower()
    if any(c in t for c in CITIES_YES):
        return "Yes"
    if any(c in t for c in CITIES_BORDER):
        return "Borderline"
    if any(c in t for c in CITIES_NO):
        return "No"
    return "To check"


def get_loc(c):
    for k in ("location", "headquarters", "headquarter", "hq", "headquartersLocation"):
        v = c.get(k)
        if isinstance(v, str) and v:
            return v
        if isinstance(v, dict):
            if v.get("linkedinText"):
                return v["linkedinText"]
            p = (v.get("parsed") or {}).get("text") or ", ".join(x for x in [v.get("city"), v.get("country")] if x)
            if p:
                return p
    locs = c.get("locations")
    if isinstance(locs, list) and locs:
        hq = next((l for l in locs if isinstance(l, dict) and l.get("headquarter")), locs[0])
        if isinstance(hq, dict):
            return (hq.get("parsed") or {}).get("text") or ", ".join(x for x in [hq.get("city"), hq.get("country")] if x)
        return str(hq)
    return ""


def get_size(c):
    r = c.get("employeeCountRange")
    if isinstance(r, dict) and r.get("start") is not None:
        lo, hi = r.get("start"), r.get("end")
        return lo, hi, f"{lo}-{hi}" if hi else f"{lo}+"
    n = c.get("employeeCount") or c.get("staffCount")
    if isinstance(n, int):
        return n, n, str(n)
    s = str(c.get("companySize") or c.get("size") or "")
    m = re.findall(r"\d[\d,]*", s)
    if m:
        lo = int(m[0].replace(",", ""))
        hi = int(m[1].replace(",", "")) if len(m) > 1 else None
        return lo, hi, s.replace(" employees", "")
    return None, None, ""


def get_inds(c):
    out = []
    for i in c.get("industries") or ([c["industry"]] if c.get("industry") else []):
        out.append(i.get("name", "") if isinstance(i, dict) else str(i))
    return [x for x in out if x]


def text_of(c):
    return " ".join(str(x) for x in [c.get("name", ""), c.get("tagline", ""), c.get("summary", ""), c.get("description", ""), c.get("headline", ""),
                                     " ".join(get_inds(c)), " ".join(c.get("specialities") or c.get("specialties") or [])])


def city_of(loc):
    return (loc or "").split(",")[0].strip()


# ---------------- search jobs ----------------
LOC = ["Israel"]
COMPANY_JOBS = [
    {"searchQuery": 'digital health OR healthtech OR telemedicine OR "remote monitoring" OR "digital therapeutics"', "locations": LOC, "takePages": 10},
    {"searchQuery": 'medical device OR medtech OR diagnostics OR "medical imaging" OR surgical', "locations": LOC, "takePages": 10},
    {"searchQuery": 'AI healthcare OR "clinical data" OR "patient" OR "hospital" OR "electronic health"', "locations": LOC, "takePages": 10},
    {"searchQuery": 'biotech OR "drug discovery" OR therapeutics OR "life sciences" OR genomics', "locations": LOC, "takePages": 10},
    {"searchQuery": 'femtech OR fertility OR "women\'s health" OR oncology OR "mental health" OR "digital pathology"', "locations": LOC, "takePages": 6},
    {"industryIds": [14, 17, 12, 15], "locations": LOC, "takePages": 20},
]
VC_JOBS = [
    {"searchQuery": "venture capital", "industryIds": [106], "locations": LOC, "takePages": 10},
    {"searchQuery": 'health OR healthtech OR "life sciences" OR medtech venture fund', "locations": LOC, "takePages": 5},
    {"searchQuery": '"venture studio" OR "venture builder" OR "incubator" OR accelerator health', "locations": LOC, "takePages": 4},
]
HH_JOBS = [
    {"searchQuery": '"executive search" OR headhunter OR headhunting', "locations": LOC, "takePages": 6},
    {"searchQuery": "recruitment healthcare OR medtech OR biotech OR \"life sciences\" OR healthtech", "locations": LOC, "takePages": 6},
    {"searchQuery": "talent acquisition startups executive recruitment", "industryIds": [104], "locations": LOC, "takePages": 8},
]
HH_WORDS = re.compile(r"executive search|head ?hunt|recruit|talent|staffing|placement|search firm|human capital|manpower|hr ", re.I)
VC_WORDS = re.compile(r"venture|capital|fund|investor|investment|incubat|accelerat|studio|seed|angel|vc\b|equity|private", re.I)


def run_jobs(jobs, mode="short", probe=False):
    seen, out = set(), []
    for j in jobs:
        inp = {"scraperMode": mode, **j}
        if probe:
            inp["takePages"] = 1
            inp["maxItems"] = 8
        status, items = apify(ACTOR_COMPANIES, inp)
        for it in items:
            key = it.get("linkedinUrl") or it.get("id") or it.get("name")
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
    return out


# ---------------- csv merge ----------------
def read_csv(p):
    return list(csv.DictReader(open(p, encoding="utf-8"))) if p.exists() else []


def write_csv(p, rows, first_cols):
    cols = list(first_cols)
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (r.get(k) or "") for k in cols})


def merge(existing, new, keyfn):
    idx = {}
    for r in existing:
        idx[norm(r["name"].split("(")[0])] = r
        if r.get("linkedin"):
            idx[slug(r["linkedin"])] = r
    added = 0
    for n in new:
        hit = idx.get(norm(n["name"].split("(")[0])) or idx.get(slug(n.get("linkedin", "")))
        if hit:
            for k, v in n.items():  # only fill blanks, never overwrite curated data
                if v and not hit.get(k):
                    hit[k] = v
            continue
        existing.append(n)
        idx[norm(n["name"].split("(")[0])] = n
        added += 1
    return added


def build_company(c):
    t = text_of(c)
    loc = get_loc(c)
    lo, hi, label = get_size(c)
    inds = get_inds(c)
    ids = {int(i.get("id")) for i in (c.get("industries") or []) if isinstance(i, dict) and str(i.get("id", "")).isdigit()}
    health = bool(HEALTH.search(t)) or bool(ids & HEALTH_IDS)
    z = zone(loc)
    fit = 0
    fit += 40 if health else 0
    if lo is not None:
        fit += 25 if 5 <= lo <= 200 else 10 if 200 < lo <= 500 else -50 if lo > 1000 else -10 if lo < 5 else 0
    fit += {"Yes": 20, "Borderline": 8, "No": -30}.get(z, 0)
    if re.search(r"\bAI\b|digital|software|platform|data", t, re.I):
        fit += 5
    return health, fit, {
        "name": (c.get("name") or "").strip(), "city": city_of(loc), "commute_zone": z,
        "segment": ", ".join(inds[:2]), "headcount": label, "website": (c.get("website") or "").replace("https://", "").replace("http://", "").rstrip("/"),
        "linkedin": c.get("linkedinUrl") or "", "signal": (c.get("tagline") or c.get("summary") or "")[:160],
        "source": "linkedin-search", "confidence": "Low", "status": "To check", "fit": str(fit),
        "business_leader_in_place": "To check", "notes": "Auto-found, not yet reviewed",
    }, loc


def main(mode):
    probe = mode == "probe"
    log("== companies")
    comp_raw = run_jobs(COMPANY_JOBS, probe=probe)
    json.dump(comp_raw[:30] if probe else comp_raw, open(RAW / "companies_raw.json", "w"), ensure_ascii=False, indent=1)
    log("== vcs")
    vc_raw = run_jobs(VC_JOBS, probe=probe)
    json.dump(vc_raw[:30] if probe else vc_raw, open(RAW / "vcs_raw.json", "w"), ensure_ascii=False, indent=1)
    log("== headhunters")
    hh_raw = run_jobs(HH_JOBS, probe=probe)
    json.dump(hh_raw[:30] if probe else hh_raw, open(RAW / "headhunters_raw.json", "w"), ensure_ascii=False, indent=1)
    log(f"raw: {len(comp_raw)} companies, {len(vc_raw)} vc-ish, {len(hh_raw)} headhunter-ish; spent {spent:.2f} USD")
    if probe:
        for name, raw in (("companies", comp_raw), ("vcs", vc_raw), ("headhunters", hh_raw)):
            if raw:
                log(name, "keys:", sorted(raw[0].keys()))
                log(name, "sample:", json.dumps(raw[0], ensure_ascii=False)[:600])
        return

    # companies
    new = []
    for c in comp_raw:
        health, fit, row, loc = build_company(c)
        israeli = "israel" in loc.lower() or row["commute_zone"] != "To check" or not loc
        if health and israeli and row["name"] and fit >= 15:
            new.append(row)
    cp = ROOT / "data" / "companies.csv"
    existing = read_csv(cp)
    a = merge(existing, new, None)
    write_csv(cp, existing, ["name", "city", "commute_zone", "segment", "stage", "last_round", "investors_known", "headcount", "business_leader_in_place",
                             "signal", "why_lydia", "warm_path", "website", "linkedin", "fit", "source", "confidence", "status", "notes"])
    log(f"companies: +{a}, total {len(existing)}")

    # vcs
    newv = []
    for c in vc_raw:
        t = text_of(c)
        health, fit, row, loc = build_company(c)
        if not row["name"] or not VC_WORDS.search(t) or ("israel" not in loc.lower() and not loc):
            continue
        h = bool(HEALTH.search(t))
        lo, _, _ = get_size(c)
        if lo is not None and lo > 500:
            continue
        newv.append({"name": row["name"], "type": "VC / fund" + ("" if h else " (multi-sector, health to check)"), "city": row["city"],
                     "commute_zone": row["commute_zone"], "health_focus": "Mentions health" if h else "To check",
                     "headcount": row["headcount"], "website": row["website"], "linkedin": row["linkedin"], "fit": str(60 if h else 30),
                     "source": "linkedin-search", "confidence": "Low", "status": "To check", "notes": (c.get("tagline") or "")[:160]})
    vp = ROOT / "data" / "vcs.csv"
    ev = read_csv(vp)
    a = merge(ev, newv, None)
    write_csv(vp, ev, ["name", "type", "city", "commute_zone", "health_focus", "stage", "ticket", "known_health_portfolio", "recent_activity", "warm_path",
                       "fit_for_lydia", "headcount", "website", "linkedin", "fit", "source", "confidence", "status", "notes"])
    log(f"vcs: +{a}, total {len(ev)}")

    # headhunters
    newh = []
    for c in hh_raw:
        t = text_of(c)
        health, fit, row, loc = build_company(c)
        if not row["name"] or not HH_WORDS.search(t) or ("israel" not in loc.lower() and not loc):
            continue
        h = bool(HEALTH.search(t))
        newh.append({"name": row["name"], "type": "Executive search / recruitment", "city": row["city"], "commute_zone": row["commute_zone"],
                     "focus": "Health / life sciences" if h else "General / tech (check for health)", "headcount": row["headcount"],
                     "website": row["website"], "linkedin": row["linkedin"], "fit": str(70 if h else 30), "source": "linkedin-search",
                     "confidence": "Low", "status": "To check", "notes": (c.get("tagline") or "")[:160]})
    hp = ROOT / "data" / "headhunters.csv"
    eh = read_csv(hp)
    a = merge(eh, newh, None)
    write_csv(hp, eh, ["name", "type", "city", "commute_zone", "focus", "headcount", "website", "linkedin", "fit", "source", "confidence", "status", "notes"])
    log(f"headhunters: +{a}, total {len(eh)}")


def locprobe():
    variants = {
        "A Israel": ["Israel"],
        "B districts": ["Tel Aviv District, Israel", "Central District, Israel"],
        "C cities": ["Tel Aviv", "Herzliya", "Petah Tikva", "Ra'anana", "Kfar Saba", "Hod HaSharon", "Ramat Gan"],
        "D metro": ["Tel Aviv-Yafo", "Greater Tel Aviv Area"],
    }
    for name, locs in variants.items():
        st, items = apify(ACTOR_COMPANIES, {"scraperMode": "short", "searchQuery": "medical", "industryIds": [14, 17], "locations": locs, "takePages": 1, "maxItems": 6})
        total = ((items[0].get("_meta") or {}).get("pagination") or {}).get("totalElements") if items else None
        log(f"LOC {name}: total={total} sample={[get_loc(i) for i in items[:6]]}")


if __name__ == "__main__":
    if not TOKEN:
        sys.exit("APIFY_TOKEN missing")
    if len(sys.argv) > 1 and sys.argv[1] == "locprobe":
        locprobe()
    else:
        main(sys.argv[1] if len(sys.argv) > 1 else "probe")
