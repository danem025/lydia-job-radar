"""Which companies and VCs on the map have an open role that fits Lydia?

Sources (all public, no login):
  1. LinkedIn guest job search filtered by company id (f_C): every open role of up to 10 companies per request.
  2. Public job boards of Greenhouse, Lever and Workable, found by guessing the company's board name and checking it belongs to the company.

Writes:
  data/hiring.json            per company / VC: open roles that fit, total open roles, where they were found
  data/companies.csv, vcs.csv  columns: hiring, open_roles
  data/radar.json             the fitting roles are added to the Radar tab (company is on her map)
"""
import csv
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect as C  # title_match, score, item_id, UA

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
UA = C.UA
NOW = datetime.now(timezone.utc)
STATS = {"li_requests": 0, "li_fail": 0, "li_jobs": 0, "ats_found": 0}
ISRAEL = re.compile(r"israel|tel[ -]aviv|herzliya|ra'?anana|petah|petach|kfar|hod ha|rosh ha|ramat|givatayim|bnei brak|or yehuda|netanya|rehovot|rishon|holon|haifa|jerusalem|yokneam|modi'?in|remote|hybrid", re.I)
FIT_ROLE = re.compile(r"chief of staff|chief (operating|business|strategy|commercial)|\bcoo\b|\bcbo\b|strateg|business operations|biz ?ops|operations (manager|director|lead|head)|"
                      r"(head|vp|vice president|director|lead|manager|senior)[^,]{0,25}\boperations\b|business development|\bbd\b|partnership|alliance|commercial (director|manager|lead|strategy)|market access|"
                      r"program (manager|director|lead)|project (manager|director)|portfolio (manager|director)|innovation (manager|director|lead)|transformation|"
                      r"business (manager|analyst|lead|unit)|general manager|managing director|country manager|go[- ]to[- ]market|pricing|reimbursement|growth (manager|lead|director|head)", re.I)
FIT_EXCLUDE = re.compile(r"\br&d\b|software|developer|\bqa\b|quality|regulatory|clinical (research|affairs|specialist)|scientist|biolog|chemist|nurse|physician|technician|"
                         r"production|manufactur|supply|planning|procurement|purchas|account(ing|ant)|budget|forecast|\berp\b|applications|\bit\b|finance|financial|treasury|tax|audit|controller|"
                         r"mechanical|electrical|algorithm|data scien|cyber|devops|engineer|sales (rep|manager|operations)|account exec|\bhr\b|human resources|"
                         r"recruit|talent|legal|counsel|customer (service|support)|receptionist|secretary|driver|warehouse|\blab\b|specialist|associate|junior|assistant|coordinator|analyst|intern", re.I)


def fits(title):
    return bool(FIT_ROLE.search(title)) and not FIT_EXCLUDE.search(title)


VC_ROLE = re.compile(r"platform|investment|venture|principal|partner|\beir\b|entrepreneur|portfolio|head of|director", re.I)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def slug(url):
    m = re.search(r"/company/([^/?#]+)", url or "")
    return m.group(1).lower() if m else ""


def read_csv(p):
    return list(csv.DictReader(open(p, encoding="utf-8"))) if p.exists() else []


def write_csv(p, rows):
    cols = []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (r.get(k) or "") for k in cols})


# ---------------- LinkedIn by company id ----------------
GUEST = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"


def li_page(ids, start):
    for _ in range(2):
        STATS["li_requests"] += 1
        try:
            r = requests.get(GUEST, params={"f_C": ",".join(ids), "location": "Israel", "start": start}, headers=UA, timeout=30)
        except Exception as e:
            log("li error", e)
            return None
        if r.status_code == 200:
            return r.text
        if r.status_code in (429, 999):
            time.sleep(30)
            continue
        STATS["li_fail"] += 1
        return None
    STATS["li_fail"] += 1
    return None


def parse_cards(html):
    out = []
    for li in BeautifulSoup(html, "html.parser").select("li"):
        a = li.select_one("a.base-card__full-link") or li.select_one("a")
        t = li.select_one(".base-search-card__title")
        if not (a and t):
            continue
        comp = li.select_one(".base-search-card__subtitle")
        cl = comp.select_one("a") if comp else None
        loc = li.select_one(".job-search-card__location")
        d = li.select_one("time")
        out.append({"title": t.get_text(strip=True), "company": comp.get_text(strip=True) if comp else "",
                    "company_slug": slug(cl.get("href")) if cl and cl.get("href") else "",
                    "location": loc.get_text(strip=True) if loc else "", "date": d.get("datetime", "") if d else "",
                    "url": a.get("href", "").split("?")[0], "source": "LinkedIn"})
    return out


def linkedin_open_roles(batch_ids):
    jobs = []
    for start in range(0, 300, 25):
        html = li_page(batch_ids, start)
        if not html:
            break
        cards = parse_cards(html)
        if not cards:
            break
        jobs += cards
        time.sleep(1.4)
    return jobs


# ---------------- public job boards ----------------
def cand_slugs(r):
    out = []
    sl = slug(r.get("linkedin", ""))
    if sl:
        out.append(sl)
    host = urlparse(("https://" + r["website"]) if r.get("website") and "://" not in r["website"] else (r.get("website") or "")).netloc.lower().replace("www.", "")
    if host:
        out.append(host.split(".")[0])
    nm = re.sub(r"\b(ltd|inc|llc|medical|health|technologies|systems|israel)\b", "", r["name"].lower().split("(")[0])
    nm = re.sub(r"[^a-z0-9]", "", nm)
    if len(nm) >= 5:
        out.append(nm)
    return list(dict.fromkeys(s for s in out if len(s) >= 4))


def name_ok(board_name, row_name):
    a, b = norm(board_name), norm(row_name.split("(")[0])
    return bool(a and b and (a[:6] in b or b[:6] in a))


def try_boards(r):
    """Returns (board, jobs) or None."""
    for sl in cand_slugs(r):
        try:
            g = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{sl}", timeout=12)
            if g.status_code == 200 and name_ok(g.json().get("name", ""), r["name"]):
                j = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{sl}/jobs", timeout=15).json().get("jobs", [])
                return f"greenhouse:{sl}", [{"title": x["title"], "location": (x.get("location") or {}).get("name", ""), "url": x["absolute_url"],
                                              "date": (x.get("updated_at") or "")[:10], "source": "Greenhouse"} for x in j]
            lv = requests.get(f"https://api.lever.co/v0/postings/{sl}?mode=json", timeout=12)
            if lv.status_code == 200 and isinstance(lv.json(), list) and lv.json():
                js = lv.json()
                if any(ISRAEL.search((x.get("categories") or {}).get("location", "") or "") for x in js) and name_ok(sl, r["name"]):
                    return f"lever:{sl}", [{"title": x["text"], "location": (x.get("categories") or {}).get("location", ""), "url": x["hostedUrl"],
                                            "date": datetime.fromtimestamp(x.get("createdAt", 0) / 1000, timezone.utc).date().isoformat(), "source": "Lever"} for x in js]
            wk = requests.get(f"https://apply.workable.com/api/v1/widget/accounts/{sl}", timeout=12)
            if wk.status_code == 200 and name_ok(wk.json().get("name", ""), r["name"]):
                return f"workable:{sl}", [{"title": x["title"], "location": ", ".join(y for y in [x.get("city"), x.get("country")] if y), "url": x.get("shortlink") or x.get("url", ""),
                                           "date": (x.get("published_on") or "")[:10], "source": "Workable"} for x in wk.json().get("jobs", [])]
        except Exception:
            continue
    return None


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    comp = read_csv(ROOT / "data" / "companies.csv")
    vcs = read_csv(ROOT / "data" / "vcs.csv")
    rows = [("c", r) for r in comp] + [("v", r) for r in vcs]

    # numeric LinkedIn company ids, saved by the earlier searches
    ids = {}
    for f in ("companies_raw.json", "vcs_raw.json", "details_raw.json"):
        p = RAW / f
        if p.exists():
            for x in json.load(open(p)):
                if x.get("id") and x.get("linkedinUrl"):
                    ids[slug(x["linkedinUrl"])] = str(x["id"])
    by_slug = {slug(r["linkedin"]): (k, r) for k, r in rows if r.get("linkedin")}
    todo = [(sl, ids[sl]) for sl in by_slug if sl in ids]
    log(f"{len(rows)} rows, {len(todo)} with a LinkedIn company id")

    found = {f"{k}:{r['name']}": {"checked": [], "open_total": 0, "jobs": [], "others": []} for k, r in rows}
    seen_urls = set()

    def add(k, r, job):
        key = f"{k}:{r['name']}"
        e = found[key]
        if job["url"] in seen_urls:
            return
        seen_urls.add(job["url"])
        e["open_total"] += 1
        rec = {k2: job.get(k2, "") for k2 in ("title", "url", "location", "date", "source")}
        ok = fits(job["title"]) or (k == "v" and bool(VC_ROLE.search(job["title"])) and not FIT_EXCLUDE.search(job["title"]))
        in_israel = bool(ISRAEL.search(job.get("location", "") or "israel"))
        if ok and in_israel:
            e["jobs"].append(rec)
        elif len(e["others"]) < 15:
            e["others"].append(rec)

    # 1) LinkedIn, 10 companies per request
    for i in range(0, len(todo), 10):
        batch = todo[i:i + 10]
        for _, _i in batch:
            pass
        jobs = linkedin_open_roles([x[1] for x in batch])
        STATS["li_jobs"] += len(jobs)
        names = {norm(by_slug[sl][1]["name"]): by_slug[sl] for sl, _ in batch}
        for j in jobs:
            hit = by_slug.get(j["company_slug"]) or names.get(norm(j["company"]))
            if hit:
                add(hit[0], hit[1], j)
        for sl, _ in batch:
            found[f"{by_slug[sl][0]}:{by_slug[sl][1]['name']}"]["checked"].append("LinkedIn")
        if (i // 10) % 10 == 0:
            log(f"  linkedin batches {i // 10 + 1}/{(len(todo) + 9) // 10}: {STATS}")
        time.sleep(1.0)

    # 2) public job boards
    def work(kr):
        k, r = kr
        return kr, try_boards(r)

    boards = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for (k, r), res in ex.map(work, rows):
            if res:
                board, js = res
                STATS["ats_found"] += 1
                boards[f"{k}:{r['name']}"] = board
                found[f"{k}:{r['name']}"]["checked"].append(board.split(":")[0].capitalize())
                for j in js:
                    add(k, r, j)
    json.dump(boards, open(ROOT / "data" / "ats_boards.json", "w"), ensure_ascii=False, indent=1)

    # write results
    today = NOW.date().isoformat()
    for k, r in rows:
        e = found[f"{k}:{r['name']}"]
        e["updated"] = today
        if e["checked"]:
            r["open_roles"] = str(e["open_total"])
            if e["jobs"]:
                r["hiring"] = "Yes: " + "; ".join(dict.fromkeys(j["title"] for j in e["jobs"]))[:180]
            else:
                r["hiring"] = "No fitting role open"
        else:
            r.setdefault("hiring", "")
    write_csv(ROOT / "data" / "companies.csv", comp)
    write_csv(ROOT / "data" / "vcs.csv", vcs)
    keep = {key: v for key, v in found.items() if v["checked"]}
    json.dump(keep, open(ROOT / "data" / "hiring.json", "w"), ensure_ascii=False, indent=1)

    # add the fitting roles to the Radar
    rp = ROOT / "data" / "radar.json"
    radar = json.load(open(rp)) if rp.exists() else []
    have = {i["id"] for i in radar}
    added = 0
    for key, e in found.items():
        k, name = key.split(":", 1)
        for j in e["jobs"]:
            it = {"id": C.item_id("li", j["url"]) if j["source"] == "LinkedIn" else C.item_id("ats", j["url"]), "kind": "job", "source": j["source"],
                  "title": j["title"], "company": name, "location": j.get("location", ""), "date": j.get("date") or today, "url": j["url"],
                  "industry": "Health / medtech (company on her map)", "detail": True, "found": today}
            if it["id"] in have:
                continue
            C.score(it)
            it["why"] = (it["why"] + "; company on her map").strip("; ")
            it["score"] = min(100, it["score"] + 20)
            if it["score"] >= C.CONFIG.get("min_score", {}).get("job", 35):
                radar.append(it)
                have.add(it["id"])
                added += 1
    radar.sort(key=lambda i: (i.get("found", ""), i.get("score", 0)), reverse=True)
    json.dump(radar, open(rp, "w"), ensure_ascii=False, indent=1)
    n_c = sum(1 for k, r in rows if k == "c" and (r.get("hiring") or "").startswith("Yes"))
    n_v = sum(1 for k, r in rows if k == "v" and (r.get("hiring") or "").startswith("Yes"))
    log(f"DONE {STATS} | companies hiring for her: {n_c} | VCs hiring: {n_v} | checked rows: {len(keep)}/{len(rows)} | radar +{added}")


if __name__ == "__main__":
    main()
