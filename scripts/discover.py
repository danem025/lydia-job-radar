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
ACTOR_EMPLOYEES = "harvestapi/linkedin-company-employees"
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


ISRAELI_PLACES = ["israel", "tel aviv", "tel-aviv", "herzliya", "ramat", "petah", "petach", "ra'anana", "raanana", "kfar", "hod ha", "rosh ha", "airport city",
                  "givatayim", "bnei brak", "or yehuda", "yehud", "netanya", "rehovot", "rishon", "holon", "haifa", "jerusalem", "beer sheva", "be'er sheva",
                  "yokneam", "caesarea", "modiin", "modi'in", "lod", "ness ziona", "nes ziona", "kiryat", "bat yam", "yavne", "hadera", "tzur", "tirat"]


def is_israeli(loc):
    t = (loc or "").lower()
    return any(p in t for p in ISRAELI_PLACES)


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
LOC = ["Tel Aviv District, Israel", "Central District, Israel"]


def q(query, ids=None, pages=5):
    j = {"searchQuery": query, "locations": LOC, "takePages": pages}
    if ids:
        j["industryIds"] = ids
    return j


# ordered by value: if the budget runs out, the least useful searches are the ones skipped
COMPANY_JOBS = [
    q("digital health", pages=8), q("healthtech", pages=8), q("medtech", pages=8), q("health", [14], 10), q("medical", [17], 10),
    q("medical device", pages=6), q("diagnostics", pages=6), q("AI", [14], 6), q("telemedicine", pages=4), q("remote patient monitoring", pages=4),
    q("digital therapeutics", pages=4), q("biotech", [12], 6), q("pharma", [15], 4), q("fertility", pages=4), q("femtech", pages=3),
    q("oncology", pages=4), q("mental health", pages=4), q("medical imaging", pages=4), q("surgical", pages=3), q("clinical", pages=4),
    q("genomics", pages=3), q("wearable", pages=3), q("healthcare AI", pages=6), q("hospital", pages=4), q("patients", pages=6),
]
VC_JOBS = [
    q("venture capital", [106], 8), q("venture", pages=6), q("health venture", pages=4), q("fund", [106], 6),
    q("incubator", pages=3), q("accelerator", pages=3), q("venture studio", pages=2), q("seed investor", pages=3),
]
HH_JOBS = [
    q("executive search", pages=4), q("headhunter", pages=3), q("recruitment healthcare", pages=3), q("recruitment medtech", pages=2),
    q("recruitment biotech", pages=2), q("talent acquisition startups", pages=3), q("executive recruitment", [104], 4),
    q("HR consulting startups", pages=2), q("management consulting healthcare", pages=3),
]
HH_WORDS = re.compile(r"executive search|head ?hunt|recruit|talent|staffing|placement|search firm|human capital|manpower|hr ", re.I)
VC_WORDS = re.compile(r"venture|capital|fund|investor|investment|incubat|accelerat|studio|seed|angel|vc\b|equity|private", re.I)


def run_jobs(jobs, mode="short", probe=False, cap=1.0):
    global spent
    start_spent = spent
    seen, out = set(), []
    for j in jobs:
        if spent - start_spent >= cap:
            log(f"section cap {cap} USD reached, skipping the rest")
            break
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


SECTORS = [("Insurtech", re.compile(r"insur", re.I)),
           ("Biotech / pharma", re.compile(r"biotech|pharma|drug|therapeutic|genom|oncolog|vaccine|cell therapy|molecul", re.I)),
           ("Medtech", re.compile(r"medical (device|equipment)|surgic|imaging|diagnos|implant|catheter|ultrasound|wearable|device|hardware", re.I)),
           ("Science tech", re.compile(r"laborator|bioinformatics|scientific|nanotech|materials|research services|deep ?tech|life sciences", re.I)),
           ("Healthtech", re.compile(r"health|care\b|clinical|patient|hospital|telemed|digital|\bAI\b|software|platform", re.I))]


def sector_of(industries, text):
    t = " ".join(industries) + " " + (text or "")
    for name, rx in SECTORS:
        if rx.search(t):
            return name
    return ""


HEALTH_IND = {"hospitals and health care", "medical equipment manufacturing", "medical device", "medical devices", "biotechnology research", "biotechnology",
              "pharmaceutical manufacturing", "mental health care", "health", "medical practices", "public health", "telehealth", "digital health"}
TECH_IND = {"software development", "it services and it consulting", "technology, information and internet", "data infrastructure and analytics",
            "research services", "computer software", "information technology & services", "internet", "technology", "artificial intelligence",
            "computer hardware manufacturing", "electrical and electronic manufacturing", "robotics", "engineering services", "business consulting and services",
            "semiconductor manufacturing", "nanotechnology research", "wireless services"}
BAD_IND = {"real estate", "environmental services", "non-profit organizations", "alternative medicine", "wellness and fitness services", "retail",
           "personal care product manufacturing", "food and beverage services", "government administration", "education", "higher education", "restaurants",
           "primary and secondary education", "individual and family services", "civic and social organizations", "construction", "hospitality",
           "advertising services", "financial services", "staffing and recruiting", "spectator sports", "consumer services"}
STRONG = re.compile(r"health|medic|biotech|pharma|clinical|therap|diagnos|patient|medtech|surg|fertil|oncolog|\bbio\b|genom|neuro|cardi|\bivf\b", re.I)
TECHW = re.compile(r"\bAI\b|software|platform|digital|device|technolog|startup|start-up|innovative|develop|algorithm|machine learning|cloud|robot|sensor|imaging|data", re.I)
CLINICW = re.compile(r"clinic|dental|orthodont|physio|dentist|private practice|aesthetic|beauty|\bspa\b|treatment center|therapy center|yoga|pilates|nutrition|cannabis|psycholog|counsel", re.I)


def build_company(c):
    t = text_of(c)
    loc = get_loc(c)
    lo, hi_, label = get_size(c)
    inds = get_inds(c)
    il = [i.lower() for i in inds]
    head = (c.get("name", "") + " " + (c.get("summary") or c.get("tagline") or ""))
    in_health = any(i in HEALTH_IND for i in il)
    strong = bool(STRONG.search(head))
    bad = any(i in BAD_IND for i in il)
    techw, clinicw = bool(TECHW.search(t)), bool(CLINICW.search(t))
    health = (in_health or (strong and any(i in TECH_IND for i in il))) and not (bad and not in_health)
    tl = t.lower()
    insur = ("insurtech" in tl) or (any(i in ("insurance", "insurance carriers") for i in il) and techw)
    sci = bool(re.search(r"scientific|laborator|bioinformat|genomic|nanotech|life science|deep ?tech", tl)) and any(
        i in TECH_IND or i in ("research services", "nanotechnology research", "biotechnology research") for i in il)
    health = health or insur or sci
    if "medical practices" in il and not techw:
        health = False
    if "mental health care" in il and clinicw and not techw:
        health = False
    z = zone(loc)
    fit = 40 if health else 0
    fit += 15 if techw else 0
    fit -= 25 if clinicw else 0
    if lo is not None:
        fit += 25 if 5 <= lo <= 200 else 10 if 200 < lo <= 500 else -50 if lo > 1000 else -10 if lo < 5 else 0
    fit += {"Yes": 20, "Borderline": 8, "No": -30}.get(z, 0)
    return health, fit, {
        "name": (c.get("name") or "").strip(), "city": city_of(loc), "commute_zone": z,
        "segment": ", ".join(inds[:2]), "headcount": label, "website": (c.get("website") or "").replace("https://", "").replace("http://", "").rstrip("/"),
        "linkedin": c.get("linkedinUrl") or "", "signal": (c.get("tagline") or c.get("summary") or "")[:160],
        "source": "linkedin-search", "confidence": "Low", "status": "To check", "fit": str(fit),
        "business_leader_in_place": "To check", "notes": "Auto-found, not yet reviewed",
        "sector": ("Insurtech" if insur and not in_health else sector_of(inds, head)),
    }, loc


def main(mode):
    probe = mode == "probe"
    rebuild = mode == "rebuild"
    if rebuild:  # no Apify call: re-filter the saved raw data
        comp_raw = json.load(open(RAW / "companies_raw.json"))
        vc_raw = json.load(open(RAW / "vcs_raw.json"))
        hh_raw = json.load(open(RAW / "headhunters_raw.json"))
        for n in ("companies", "vcs", "headhunters"):
            p0 = ROOT / "data" / f"{n}.csv"
            keep = [r for r in read_csv(p0) if r.get("source") != "linkedin-search"]
            if p0.exists():
                write_csv(p0, keep, list(keep[0].keys()) if keep else ["name"])
    else:
        log("== companies")
        comp_raw = run_jobs(COMPANY_JOBS, probe=probe, cap=float(os.environ.get('CAP_COMPANIES', '2.0')))
        json.dump(comp_raw[:30] if probe else comp_raw, open(RAW / "companies_raw.json", "w"), ensure_ascii=False, indent=1)
        log("== vcs")
        vc_raw = run_jobs(VC_JOBS, probe=probe, cap=float(os.environ.get('CAP_VC', '0.5')))
        json.dump(vc_raw[:30] if probe else vc_raw, open(RAW / "vcs_raw.json", "w"), ensure_ascii=False, indent=1)
        log("== headhunters")
        hh_raw = run_jobs(HH_JOBS, probe=probe, cap=float(os.environ.get('CAP_HH', '0.5')))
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
        if health and is_israeli(loc) and re.search(r"[A-Za-z0-9\u0590-\u05FF]", row["name"]) and fit >= 15:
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
        if not row["name"] or not VC_WORDS.search(t) or not is_israeli(loc):
            continue
        if re.search(r"capitalist|angel investor|investor\)?$|\bCEO\b|partner at", row["name"], re.I):
            continue  # individuals, not funds
        h = bool(STRONG.search(row["name"] + " " + (c.get("summary") or "")))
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
        if not row["name"] or not HH_WORDS.search(t) or not is_israeli(loc):
            continue
        h = bool(STRONG.search(row["name"] + " " + (c.get("summary") or "")))
        ex = bool(re.search(r"executive search|head ?hunt|executive recruit|search firm|c-level|c-suite|senior (management|leadership) (search|recruit)", t, re.I))
        person = bool(re.search(r"^[A-Z][a-z]+ [A-Z][a-z]+ ?[-–|]", row["name"]))
        newh.append({"name": row["name"], "type": "Individual recruiter" if person else ("Executive search" if ex else "Recruitment / HR / staffing"), "city": row["city"], "commute_zone": row["commute_zone"],
                     "focus": "Health / life sciences" if h else "General / tech (check for health)", "headcount": row["headcount"],
                     "website": row["website"], "linkedin": row["linkedin"], "fit": str((70 if h else 30) + (20 if ex else 0) - (15 if person else 0)), "source": "linkedin-search",
                     "confidence": "Low", "status": "To check", "notes": (c.get("tagline") or "")[:160]})
    hp = ROOT / "data" / "headhunters.csv"
    eh = read_csv(hp)
    a = merge(eh, newh, None)
    write_csv(hp, eh, ["name", "type", "city", "commute_zone", "focus", "headcount", "website", "linkedin", "fit", "source", "confidence", "status", "notes"])
    log(f"headhunters: +{a}, total {len(eh)}")


EMP_TITLES = ["COO", "Chief Operating Officer", "Chief of Staff", "VP Operations", "VP Business Operations", "Head of Operations", "Director of Operations",
              "Operations Director", "Director of Business Operations", "Head of Business Operations", "Chief Business Officer", "VP Strategy",
              "Head of Strategy", "General Manager", "VP Business Development", "Managing Director"]


def flat(o):
    return json.dumps(o, ensure_ascii=False)


OPS_CORE = re.compile(r"chief operating|\bcoo\b|chief of staff|operations|operating|\bops\b|strateg|chief business|\bcbo\b|general manager|managing director|business development|corporate development|chief commercial|\bcco\b|chief growth|delivery", re.I)
OPS_LEVEL = re.compile(r"chief|\bvp\b|vice president|\bsvp\b|\bevp\b|head of|head,|director|general manager|managing director|\bgm\b|president|\bcoo\b|\bcbo\b|\bcco\b", re.I)


class _OpsTitle:
    @staticmethod
    def search(t):
        t = t or ""
        return OPS_CORE.search(t) and OPS_LEVEL.search(t)


OPS_TITLE = _OpsTitle()


def apply_enrichment(rows, top, det, emp):
    by_slug = {slug(r["linkedin"]): r for r in top}
    # company details: size, founding, website, funding
    for d in det:
        r = by_slug.get(slug(d.get("linkedinUrl", "")) or (d.get("universalName") or "").lower())
        if not r:
            continue
        lo, hi, label = get_size(d)
        if label:
            r["headcount"] = label
        if d.get("website") and not r.get("website"):
            r["website"] = d["website"].replace("https://", "").replace("http://", "").rstrip("/")
        f = (d.get("foundedOn") or {}).get("year") if isinstance(d.get("foundedOn"), dict) else None
        fd = d.get("fundingData")
        if isinstance(fd, dict) and fd:
            lr = fd.get("lastFundingRound") or fd.get("lastRound") or {}
            if isinstance(lr, dict) and lr:
                r["last_round"] = " ".join(str(x) for x in [lr.get("fundingType") or lr.get("roundType") or lr.get("type"), lr.get("moneyRaised") or lr.get("amount"),
                                                           lr.get("announcedOn") or lr.get("date")] if x)[:80]
                inv = lr.get("leadInvestors") or lr.get("investors") or []
                names = [i.get("name") if isinstance(i, dict) else str(i) for i in inv]
                if names:
                    r["investors_known"] = ", ".join(n for n in names if n)[:160]
            elif fd.get("numFundingRounds") or fd.get("totalFundingRaised"):
                r["last_round"] = f"funding rounds: {fd.get('numFundingRounds', '?')}"
        extra = []
        if f:
            extra.append(f"founded {f}")
        if d.get("specialities"):
            extra.append("specialities: " + ", ".join((d.get("specialities") or [])[:5]))
        if extra:
            r["notes"] = "Auto-found; " + "; ".join(extra)
        r["confidence"] = "Medium" if (label and (r.get("last_round") or r.get("investors_known"))) else "Low"
        # a better fit score now that we know the size
        base = int(r.get("fit") or 0)
        if lo is not None:
            base += 25 if 5 <= lo <= 200 else 10 if 200 < lo <= 500 else -50 if lo > 1000 else -10 if lo < 5 else 0
        r["fit"] = str(base + (10 if r.get("last_round") else 0))
    # business leaders: match each profile's current position to a target company by name
    found = {}
    name_to_slug = {norm(r["name"]): sl for sl, r in by_slug.items()}
    for p in emp:
        who = " ".join(x for x in [p.get("firstName"), p.get("lastName")] if x)
        for pos in p.get("currentPositions") or []:
            if pos.get("current") is False:
                continue
            cn = norm(pos.get("companyName"))
            sl = name_to_slug.get(cn) or next((v for k, v in name_to_slug.items() if cn and (cn in k or k in cn) and min(len(cn), len(k)) >= 5), None)
            if sl and OPS_TITLE.search(pos.get("title") or ""):
                found.setdefault(sl, []).append(f"{who} ({(pos.get('title') or '')[:60]})")
    for sl, r in by_slug.items():
        if sl in found:
            r["business_leader_in_place"] = "Yes: " + "; ".join(dict.fromkeys(found[sl]))[:200]
            if (r.get("why_lydia") or "").startswith("Small company"):
                r["why_lydia"] = ""
        elif sl in EMP_DONE:
            r["business_leader_in_place"] = "None found on LinkedIn (partial check)"
            if "no COO" not in (r.get("why_lydia") or ""):
                r["why_lydia"] = f"Small company ({r.get('headcount', '?')}) with no COO / Chief of Staff / ops leader found on LinkedIn: possible cold-email target"
                r["fit"] = str(int(r.get("fit") or 0) + 15)
    return len(found)


EMP_DONE = set()


def enrich(mode):
    cp = ROOT / "data" / "companies.csv"
    rows = read_csv(cp)
    cand = [r for r in rows if r.get("source") == "linkedin-search" and r.get("linkedin") and r.get("commute_zone") in ("Yes", "Borderline", "To check")]
    cand.sort(key=lambda r: -int(r.get("fit") or 0))
    top = cand[:100]
    urls = [r["linkedin"] for r in top]
    if mode == "enrich":
        _, det = apify("harvestapi/linkedin-company", {"companies": urls})
        json.dump(det, open(RAW / "details_raw.json", "w"), ensure_ascii=False, indent=1)
        _, emp = apify(ACTOR_EMPLOYEES, {"profileScraperMode": "Short ($4 per 1k)", "companies": urls[:70], "jobTitles": EMP_TITLES, "maxItems": 90})
        json.dump(emp, open(RAW / "employees_raw.json", "w"), ensure_ascii=False, indent=1)
    else:
        det = json.load(open(RAW / "details_raw.json"))
        emp = json.load(open(RAW / "employees_raw.json"))
    for r in top[:70]:
        EMP_DONE.add(slug(r["linkedin"]))
    n = apply_enrichment(rows, top, det, emp)
    write_csv(cp, rows, list(rows[0].keys()))
    log(f"enrich: {len(det)} details, {len(emp)} profiles, {n} companies with a business leader; spent {spent:.3f} USD")
    if det:
        log("details keys:", sorted(det[0].keys()))
        log("fundingData sample:", flat([d.get("fundingData") for d in det if d.get("fundingData")][:2])[:700])
    if emp:
        log("employee keys:", sorted(emp[0].keys()))
        log("employee sample:", flat(emp[0])[:700])


CHECKED = RAW / "emp_checked.json"


def load_checked(rows):
    if CHECKED.exists():
        return set(json.load(open(CHECKED)))
    # first time: whatever already carries a verdict was searched
    return {slug(r["linkedin"]) for r in rows if r.get("linkedin") and (r.get("business_leader_in_place") or "").startswith(("Yes", "None found"))}


def save_checked(c):
    json.dump(sorted(c), open(CHECKED, "w"))


def enrich_emp(mode):
    """Look for ops leaders (COO, or Director / VP level in operations, strategy, general management). Free Apify plan: 20 companies and 25 profiles per run."""
    cp = ROOT / "data" / "companies.csv"
    rows = read_csv(cp)
    for r in rows:  # undo the wrong "None found" labels from the first attempt
        if (r.get("business_leader_in_place") or "").startswith("None found") and r.get("source") == "linkedin-search" and not CHECKED.exists():
            pass
    checked = load_checked(rows)
    cand = [r for r in rows if r.get("source") == "linkedin-search" and r.get("linkedin") and r.get("commute_zone") in ("Yes", "Borderline") and not r.get("hq")]
    cand.sort(key=lambda r: -int(r.get("fit") or 0))
    top = cand[:int(os.environ.get("EMP_N", "40"))]
    seeds_ = [r for r in rows if "seed list" in (r.get("notes") or "") and r.get("linkedin") and r not in top]
    abroad = [r for r in rows if r.get("hq") and r.get("linkedin") and r not in top and r not in seeds_]
    top = top + seeds_ + abroad
    if mode == "enrich_emp":
        emp = []
        todo = [r for r in top[:int(os.environ.get("EMP_N", "40"))] if slug(r["linkedin"]) not in checked]
        for i in range(0, len(todo), 20):
            ch = todo[i:i + 20]
            st, items = apify(ACTOR_EMPLOYEES, {"profileScraperMode": "Short ($4 per 1k)", "companies": [r["linkedin"] for r in ch], "jobTitles": EMP_TITLES, "maxItems": 25})
            emp += items
            if items:
                checked |= {slug(r["linkedin"]) for r in ch}
        json.dump(emp, open(RAW / "employees_raw.json", "w"), ensure_ascii=False, indent=1)
        save_checked(checked)
    emp = json.load(open(RAW / "employees_raw.json"))
    seen_ids = {e.get("id") for e in emp}
    for name in ("employees_seed.json", "employees_abroad.json"):
        extra = RAW / name
        if extra.exists():
            emp += [e for e in json.load(open(extra)) if e.get("id") not in seen_ids]
            seen_ids |= {e.get("id") for e in emp}
    EMP_DONE.clear()
    EMP_DONE.update(checked)
    n = apply_enrichment(rows, top, [], emp)
    write_csv(cp, rows, list(rows[0].keys()))
    log(f"enrich_emp: {len(emp)} profiles, {n} companies with an ops leader; searched companies: {len(checked)}; spent {spent:.3f} USD")


def emp_abroad():
    """Ops-leader search for the companies headquartered abroad that have the most staff in Israel."""
    cp = ROOT / "data" / "companies.csv"
    rows = read_csv(cp)
    checked = load_checked(rows)
    def il_n(r):
        m = re.search(r"about (\d+) employees", r.get("israel_presence") or "")
        return int(m.group(1)) if m else 0
    cand = [r for r in rows if r.get("hq") and r.get("linkedin") and slug(r["linkedin"]) not in checked and il_n(r) >= 8]
    cand.sort(key=lambda r: -il_n(r))
    cand = cand[:int(os.environ.get("ABROAD_EMP_N", "14"))]
    log("searching ops leaders at:", [(r["name"], il_n(r)) for r in cand])
    if cand:
        st, items = apify(ACTOR_EMPLOYEES, {"profileScraperMode": "Short ($4 per 1k)", "companies": [r["linkedin"] for r in cand], "jobTitles": EMP_TITLES, "maxItems": int(os.environ.get("EMP_MAX", "25"))})
        json.dump(items, open(RAW / "employees_abroad.json", "w"), ensure_ascii=False, indent=1)
        if items:
            checked |= {slug(r["linkedin"]) for r in cand}
            save_checked(checked)
    enrich_emp("enrich_parse")


def israel_info(d):
    il = [l for l in (d.get("locations") or []) if isinstance(l, dict) and (l.get("country") == "IL" or "israel" in ((l.get("parsed") or {}).get("text") or "").lower())]
    cities = [((l.get("parsed") or {}).get("city") or l.get("city") or "") for l in il]
    cnt = 0
    for st in d.get("peopleStats") or []:
        if str(st.get("statTitle", "")).lower() == "locations":
            for v in st.get("values", []):
                if str(v.get("title", "")).strip().lower() == "israel":
                    cnt = max(cnt, int(v.get("count") or 0))
    hq = next((l for l in (d.get("locations") or []) if isinstance(l, dict) and l.get("headquarter")), None)
    hq_text = ((hq or {}).get("parsed") or {}).get("text") or ""
    return [c for c in cities if c], cnt, hq_text


def row_from_details(d, force=False):
    cities, cnt, hq_text = israel_info(d)
    if not (cnt >= 3 or force):
        return None
    lo, hi, label = get_size(d)
    inds = get_inds(d)
    city = cities[0] if cities else city_of(hq_text)
    z = zone(city) if cities else ("To check" if cnt else "No")
    abroad = bool(hq_text) and not is_israeli(hq_text)
    presence = ""
    if cities or cnt:
        presence = "Israeli office: " + (", ".join(dict.fromkeys(cities)) or "?") + (f"; about {cnt} employees on LinkedIn in Israel" if cnt else "")
    return {"name": (d.get("name") or "").strip(), "sector": sector_of(inds, (d.get("tagline") or "") + " " + (d.get("description") or "")[:300] + " " + (d.get("name") or "")),
            "city": city, "commute_zone": z, "segment": ", ".join(inds[:2]), "headcount": label,
            "website": (d.get("website") or "").replace("https://", "").replace("http://", "").rstrip("/"), "linkedin": d.get("linkedinUrl") or "",
            "signal": (d.get("tagline") or d.get("description") or "")[:160], "hq": hq_text if abroad else "", "israel_presence": presence,
            "source": "linkedin-search", "confidence": "Medium" if label else "Low", "status": "To check", "fit": "100" if force else "75",
            "business_leader_in_place": "To check", "notes": "Auto-found" + ("; HQ abroad, Israeli office" if abroad else "") + ("; added from the seed list" if force else "")}


def q(query, ids=None, pages=2):
    j = {"searchQuery": query, "locations": LOC, "takePages": pages}
    if ids:
        j["industryIds"] = ids
    return j


# ordered by value: the sectors the map did not cover yet come first
EXPAND_JOBS = [q(x) for x in ["insurtech", "insurance technology", "insurance AI", "claims automation", "underwriting platform", "health insurance platform"]] + \
              [q(x) for x in ["life sciences software", "laboratory automation", "bioinformatics", "genomics platform", "scientific instruments", "drug discovery AI", "synthetic biology", "materials science", "nanotechnology"]] + \
              [q(x) for x in ["remote patient monitoring platform", "clinical AI", "hospital software", "health data platform", "care coordination", "radiology AI", "pathology AI", "cardiology AI",
                               "sleep", "diabetes", "women's health", "mental health platform", "clinical trials", "digital pathology", "surgical robotics", "wearable sensors", "digital health startup", "medtech startup"]]


def expand():
    cp = ROOT / "data" / "companies.csv"
    rows = read_csv(cp)
    for r in rows:  # backfill the sector of everything already on the map
        if not r.get("sector"):
            r["sector"] = sector_of([x.strip() for x in (r.get("segment") or "").split(",") if x.strip()], r["name"] + " " + (r.get("signal") or ""))
    # a) new searches (insurtech, science tech, more health) + the old raw results, with the wider sector gate
    comp_raw = run_jobs(EXPAND_JOBS, cap=float(os.environ.get("CAP_COMPANIES", "1.4")))
    json.dump(comp_raw, open(RAW / "companies_raw2.json", "w"), ensure_ascii=False, indent=1)
    old_raw = json.load(open(RAW / "companies_raw.json"))
    new, abroad, seen = [], [], set()
    have = {slug(r.get("linkedin", "")) for r in rows} | {norm(r["name"]) for r in rows}
    for c in comp_raw + old_raw:
        key = slug(c.get("linkedinUrl", "")) or norm(c.get("name"))
        if key in seen or key in have or norm(c.get("name")) in have:
            continue
        seen.add(key)
        health, fit, row, loc = build_company(c)
        if not (health and row["name"] and re.search(r"[A-Za-z0-9\u0590-\u05FF]", row["name"]) and fit >= 15):
            continue
        (new if is_israeli(loc) else abroad).append(row if is_israeli(loc) else (fit, c))
    a = merge(rows, new, None)
    log(f"expand: +{a} companies with an Israeli HQ; {len(abroad)} candidates with HQ abroad")
    # b) HQ abroad: keep the ones with real staff in Israel
    abroad.sort(key=lambda x: -x[0])
    urls = [c["linkedinUrl"] for _, c in abroad[:int(os.environ.get("HQ_ABROAD_N", "100"))] if c.get("linkedinUrl")]
    if urls:
        _, det = apify("harvestapi/linkedin-company", {"companies": urls})
        json.dump(det, open(RAW / "details_hqabroad2.json", "w"), ensure_ascii=False, indent=1)
        names = {norm(r["name"]) for r in rows}
        add = [r for r in (row_from_details(d) for d in det) if r and r["name"] and norm(r["name"]) not in names]
        rows += add
        log(f"expand: +{len(add)} companies headquartered abroad with at least 3 people in Israel")
    write_csv(cp, rows, list(dict.fromkeys(list(rows[0].keys()) + ["sector", "hq", "israel_presence"])))
    # c) ops leaders (COO or Director / VP level) for the best-ranked companies not searched yet
    enrich_emp("enrich_emp")
    log(f"expand done; spent {spent:.3f} USD")


def landscape():
    cp = ROOT / "data" / "companies.csv"
    rows = read_csv(cp)
    seeds = [l.strip() for l in open(ROOT / "data" / "seed_companies.txt", encoding="utf-8") if l.strip() and not l.startswith("#")]
    new = []
    # a) seed companies: details + ops-leader search
    _, det = apify("harvestapi/linkedin-company", {"companies": seeds})
    json.dump(det, open(RAW / "details_seed.json", "w"), ensure_ascii=False, indent=1)
    seed_rows = [r for r in (row_from_details(d, force=True) for d in det) if r and r["name"]]
    new += seed_rows
    _, emp = apify(ACTOR_EMPLOYEES, {"profileScraperMode": "Short ($4 per 1k)", "companies": seeds[:20], "jobTitles": EMP_TITLES, "maxItems": 25})
    json.dump(emp, open(RAW / "employees_seed.json", "w"), ensure_ascii=False, indent=1)
    if emp:
        ck = load_checked(rows)
        ck |= {slug(u) for u in seeds[:20]}
        save_checked(ck)
    # b) companies found by the Israeli-office search whose HQ is abroad
    raw = json.load(open(RAW / "companies_raw.json"))
    have = {slug(r.get("linkedin", "")) for r in rows} | {norm(r["name"]) for r in rows}
    cand = []
    for c in raw:
        loc = get_loc(c)
        if is_israeli(loc) or slug(c.get("linkedinUrl", "")) in have or norm(c.get("name")) in have:
            continue
        health, fit, row, _ = build_company(c)
        if health and row["name"] and re.search(r"[A-Za-z0-9]", row["name"]):
            cand.append((fit, c))
    cand.sort(key=lambda x: -x[0])
    n = int(os.environ.get("HQ_ABROAD_N", "35"))
    urls = [c["linkedinUrl"] for _, c in cand[:n] if c.get("linkedinUrl")]
    log(f"hq-abroad candidates: {len(cand)}, checking the best {len(urls)}")
    if urls and spent < BUDGET:
        _, det2 = apify("harvestapi/linkedin-company", {"companies": urls})
        json.dump(det2, open(RAW / "details_hqabroad.json", "w"), ensure_ascii=False, indent=1)
        new += [r for r in (row_from_details(d) for d in det2) if r and r["name"]]
    # merge: seeds replace weaker auto rows with the same name
    names = {norm(r["name"]): r for r in rows}
    added = set()
    for r in new:  # seeds come first in `new`; a later duplicate never overwrites them
        k = norm(r["name"])
        if k in added:
            continue
        old = names.get(k)
        if old:
            old.update({kk: v for kk, v in r.items() if v})
        else:
            rows.append(r)
            names[k] = r
        added.add(k)
    write_csv(cp, rows, list(dict.fromkeys(list(rows[0].keys()) + ["hq", "israel_presence"])))
    log(f"landscape: +{len(new)} rows ({len(seed_rows)} seeds), total {len(rows)}; spent {spent:.3f} USD")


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


HH_EXPAND = [q(x, pages=3) for x in [
    "executive search healthcare", "executive search life sciences", "executive search medtech", "executive search biotech", "executive search digital health",
    "executive search insurance", "executive search insurtech", "executive search venture capital", "executive search startups", "executive search C-level",
    "COO search", "recruitment pharma", "recruitment medical devices", "recruitment life sciences", "recruitment insurance", "recruitment fintech insurtech",
    "senior management recruitment", "leadership recruitment Israel", "headhunters Israel", "boutique executive search", "talent partner venture capital",
    "השמה בכירים", "איתור מנהלים", "השמת מנהלים בכירים", "השמה ביוטק פארמה", "השמה מכשור רפואי", "השמה ביטוח", "חברת השמה הייטק"]]
HH_FOCUS = [("Health / life sciences", r"health|medic|biotech|pharma|clinical|life ?science|medtech|ביוטק|פארמה|רפוא|בריאות|מכשור"),
            ("Insurance / insurtech", r"insur|ביטוח|insurtech"), ("VC / startups", r"venture|startup|vc\b|הייטק|סטארט")]


def headhunters():
    raw = run_jobs(HH_EXPAND, cap=float(os.environ.get("CAP_HH", "1.0")))
    json.dump(raw, open(RAW / "headhunters_raw2.json", "w"), ensure_ascii=False, indent=1)
    hp = ROOT / "data" / "headhunters.csv"
    eh = read_csv(hp)
    newh = []
    for c in raw:
        t = text_of(c)
        health, fit, row, loc = build_company(c)
        if not row["name"] or not HH_WORDS.search(t + " " + row["name"]) or not is_israeli(loc):
            continue
        foc = [lab for lab, rx in HH_FOCUS if re.search(rx, t, re.I)]
        ex = bool(re.search(r"executive search|head ?hunt|executive recruit|search firm|c-level|c-suite|senior (management|leadership)|איתור|בכירים", t, re.I))
        person = bool(re.search(r"^[A-Z][a-z]+ [A-Z][a-z]+ ?[-–|]", row["name"]))
        newh.append({"name": row["name"], "type": "Individual recruiter" if person else ("Executive search" if ex else "Recruitment / HR / staffing"), "city": row["city"],
                     "commute_zone": row["commute_zone"], "focus": ", ".join(foc) or "General / tech (check for health)", "headcount": row["headcount"],
                     "website": row["website"], "linkedin": row["linkedin"], "fit": str((30 + 25 * len(foc)) + (20 if ex else 0) - (15 if person else 0)),
                     "source": "linkedin-search", "confidence": "Low", "status": "To check", "notes": (c.get("tagline") or "")[:160]})
    a = merge(eh, newh, None)
    write_csv(hp, eh, ["name", "type", "city", "commute_zone", "focus", "headcount", "website", "linkedin", "fit", "source", "confidence", "status", "notes"])
    log(f"headhunters: +{a}, total {len(eh)}; spent {spent:.2f} USD")


if __name__ == "__main__":
    if not TOKEN and (len(sys.argv) < 2 or sys.argv[1] not in ("rebuild", "enrich_parse")):
        sys.exit("APIFY_TOKEN missing")
    if len(sys.argv) > 1 and sys.argv[1] == "locprobe":
        locprobe()
    elif len(sys.argv) > 1 and sys.argv[1] == "expand":
        expand()
    elif len(sys.argv) > 1 and sys.argv[1] == "headhunters":
        headhunters()
    elif len(sys.argv) > 1 and sys.argv[1] == "landscape":
        landscape()
        enrich_emp("enrich_parse")  # re-read the ops leaders with the broader Director / VP rule, including the seed companies
    elif len(sys.argv) > 1 and sys.argv[1] in ("enrich", "enrich_parse_old"):
        enrich(sys.argv[1])
    elif len(sys.argv) > 1 and sys.argv[1] == "emp_abroad":
        emp_abroad()
    elif len(sys.argv) > 1 and sys.argv[1] in ("enrich_emp", "enrich_parse"):
        enrich_emp(sys.argv[1])
    else:
        main(sys.argv[1] if len(sys.argv) > 1 else "probe")
