"""Daily collector for Lydia's Job Radar.

Pulls new items from free sources, scores them for Lydia, and merges them
into data/radar.json (deduplicated, last 60 days kept).

Sources:
  - LinkedIn public job search (guest pages, no login)
  - Google News RSS (funding rounds, FDA news, hiring news, mapped companies)
  - Greenhouse / Lever public job boards (companies listed in config)
  - Apify LinkedIn posts (optional, only if APIFY_TOKEN and an actor are set)

Run: python3 scripts/collect.py
"""
import csv
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus

import requests
import feedparser
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
OUT = ROOT / "data" / "radar.json"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
NOW = datetime.now(timezone.utc)


def log(*a):
    print(*a, file=sys.stderr)


def load_map():
    def rows(name):
        p = ROOT / "data" / f"{name}.csv"
        return list(csv.DictReader(open(p, encoding="utf-8"))) if p.exists() else []
    return rows("companies"), rows("vcs")


COMPANIES, VCS = load_map()
GENERIC = re.compile(r"\b(israel|health|medical|digital|innovation|technolog\w*|venture\w*|capital|fund|group|systems|solutions|medicine|bio|pharma)\b", re.I)


def usable_name(r):
    """Only names that cannot be mistaken for a common word: curated rows, or top-ranked auto rows with a specific name."""
    n = r["name"].split("(")[0].strip()
    if len(n) < 6:
        return False
    if r.get("source") != "linkedin-search":
        return True
    return int(r.get("fit") or 0) >= 100 and not GENERIC.search(n)


MAPPED = {c["name"].split("(")[0].strip().lower(): c for c in COMPANIES if usable_name(c)}
MAPPED.update({v["name"].split("(")[0].strip().lower(): v for v in VCS if v.get("source") != "linkedin-search" and usable_name(v)})


def item_id(*parts):
    return hashlib.sha1("|".join(p or "" for p in parts).encode()).hexdigest()[:16]


# ---------------- scoring ----------------
DOMAIN = re.compile("|".join(CONFIG["domain_keywords"]), re.I)
NEWS_JUNK = re.compile(r"simply wall|stock ?titan|yahoo finance|marketscreener|tipranks|seeking alpha|investing\.com|benzinga|zacks|motley fool|"
                       r"stocktwits|nasdaq\.com|stockhouse|financial content|seasonal returns|price target|overvalued|undervalued|shares? (rise|fall|jump|drop)", re.I)


STATS = {"detail_ok": 0, "detail_status": {}, "kept_candidates": 0}
NEWS_JUNK_EXTRA = re.compile(r"stock price|, news, quote|estimates|tradingview|trading|nasdaq:|nyse:|\(drts|\bdrtsw\b|ticker|chart|forecast|dividend", re.I)


# Lydia = COO / Chief of Staff / strategy / BizOps / business development / general management / VC platform.
# A job only passes if its title contains one of these CORE roles (no generic "manager", no product/marketing/project roles).
TITLE_ROLE = re.compile(r"ראש מטה|סמנכ.?ל\w* (תפעול|אסטרטגי|פיתוח עסקי|עסקים|שותפויות|צמיחה)|מנכ.?ל|מנהל\w*\W+(תפעול|אסטרטגי|פיתוח עסקי)|ראש\w*\W+(תחום |צוות )?(תפעול|אסטרטגי|פיתוח עסקי)|"
                        r"chief of staff|chief operating|\bcoo\b|chief business|chief strategy|\bcbo\b|\bcso\b|business operations|biz ?ops|bizops|strateg(y|ic) (&|and)? ?(operations|planning|partnerships|initiatives|projects)|"
                        r"(vp|vice president|director|head|lead|manager|chief|svp|evp)[ ,\-–of]*(of )?(corporate )?(strategy|strategic|operations|business development|business operations|partnerships|transformation|general management|business)|"
                        r"strategy (&|and) ops|strategy lead|strategy manager|operations (lead|manager|director)|general manager|managing director|entrepreneur in residence|venture (partner|builder)|"
                        r"(vp|vice president|director|head|svp|evp|chief)\\b.{0,40}\\b(strateg\\w*|operations|business development|partnerships|transformation)|"
                        r"head of (platform|portfolio operations|value creation)|(platform|value creation|portfolio operations) (lead|manager|director|partner)|business development (director|manager|lead|head)", re.I)
TITLE_LEVEL = re.compile(r"סמנכ|מנכ|מנהל|ראש|בכיר|chief|\bvp\b|vice president|head|director|\blead\b|senior|manager|principal|partner|general|\bevp\b|\bsvp\b|president|\bgm\b|\bceo\b", re.I)
TITLE_EXCLUDE = re.compile(r"מכירות|שיווק דיגיטלי|משאבי אנוש|לוגיסטיקה|מחסן|נהג|רכש|הנהלת חשבונות|מהנדס|אחות|רופא|טכנאי|קבלה|מעבדה|מחקר|רגולט|קליני|"
                           r"hr business|human resources|\bhr\b|talent|recruit|customer service|customer success|support|legal|counsel|payroll|accountant|accounting|finance manager|financial|treasury|"
                           r"\btax\b|audit|\bit\b|devops|engineer|developer|software|data scien|\bsales\b|account manager|key account|account exec|supply chain|logistics|procurement|purchas|merchandis|"
                           r"\bstore\b|branch|nurse|pharmacist|physician|teacher|clinical|regulatory|scientist|research|r&d|laborator|pharmacovigilance|drug safety|biostat|process development|"
                           r"formulation|analytical|validation|manufactur|production|packaging|warehouse|facilit|office manager|administrat|secretary|receptionist|driver|technician|"
                           r"כספים|תוכן|קהילות|התנדבות|\bplant\b|lab operations|\bcfo\b|finance|financial|ממשקים|עובדים זרים|בית מלאכה|product|marketing|acquisition|growth|project manager|program manager|programme|\bgenai\b|\bai (labs|solutions|enablement)|\bsite\b|opex|clinical|trial|sales|brand|customer|crm|\bseo\b|content|social media|פרויקט|שיווק|מוצר|\bqa\b|quality|assistant|coordinator|intern\b|junior|cashier|chef|cleaner|security guard|"
                           r"algorithm|backend|frontend|infrastructure|tech lead|technical lead|team lead|biolog|distribution center|\bux\b|product design|product designer|"
                           r"medical manager|medical writing|medical excellence|"
                           r"medical science|dmpk|hotel|hospitality|information technology|enterprise applications|business applications|"
                           r"ai solutions|ai enablement|ai labs|\bgrc\b|embedded|"
                           r"רפוא|אח/ות|אסתטי|התפתחות הילד|scientific director|business complex|מרפא|רפואי|סיעוד|אחיות|טיפת חלב|פיזיותרפ|בריאות הנפש|שירות לקוחות|חשבונות|חשב/ת|חיתום|חותם|חתמ|תביעות|סוכן|אחזקה|הנדסה|חשמל|מזכיר|טכנולוג|אבטחת|תשתיות|פארמה|מרכז לוגיסטי|שכונת|סניף|מרחב|מוקד|בית חולים|מנהל/ת איכות|מנהל.ת איכות", re.I)


def title_match(item):
    t = (item.get("title") or "").lower() if item["kind"] == "job" else f"{item.get('title','')} {item.get('summary','')}".lower()
    if item["kind"] == "job" and TITLE_EXCLUDE.search(t):
        return None
    lvl = TITLE_LEVEL.search(t)
    if not lvl:
        return None
    role = TITLE_ROLE.search(t)
    if item["kind"] == "job" and not role:
        return None
    return (role or lvl).group(0)


STATS = {"detail_ok": 0, "detail_status": {}, "kept_candidates": 0}
NEWS_JUNK_EXTRA = re.compile(r"stock price|, news, quote|estimates|tradingview|trading|nasdaq:|nyse:|\(drts|\bdrtsw\b|ticker|chart|forecast|dividend", re.I)
STRONG_DOMAIN = re.compile(r"מטופל|קליני|פארמה|ביוטק|מכשור רפואי|ביטוח|\bpatients?\b|clinical|medtech|medical device|biotech|pharma\w*|healthtech|insurtech|\bFDA\b|diagnostic\w*|hospitals?|life sciences?|underwriting", re.I)


def job_details(item):
    """Open the public LinkedIn posting to read its industry and description (no login)."""
    m = re.search(r"(\d{8,})", item.get("url", ""))
    if not m:
        return
    try:
        r = requests.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}", headers=UA, timeout=20)
        STATS["detail_status"][r.status_code] = STATS["detail_status"].get(r.status_code, 0) + 1
        if r.status_code != 200:
            return
        soup = BeautifulSoup(r.text, "html.parser")
        desc = soup.select_one(".show-more-less-html__markup")
        crit = [c.get_text(" ", strip=True) for c in soup.select(".description__job-criteria-item")]
        ind = next((c for c in crit if c.lower().startswith("industries")), "")
        item["industry"] = ind.replace("Industries", "", 1).strip()
        item["summary"] = (desc.get_text(" ", strip=True) if desc else "")[:700]
        item["detail"] = True
        STATS["detail_ok"] += 1
    except Exception as e:
        log("detail error", e)


def score(item):
    """Simple, explainable score (0-100) plus a short 'why' line."""
    text = f"{item.get('title','')} {item.get('company','')} {item.get('location','')} {item.get('summary','')} {item.get('industry','')}".lower()
    pts, why = 0, []

    if item["kind"] != "news":
        tm = title_match(item)
        if tm:
            pts += 35
            why.append(f"target role: {tm}")
    if item["kind"] == "job" and not why:
        pts -= 60
        why.append("not a target role")
    hits = [k for k in CONFIG["health_keywords"] if k.lower() in text]
    if hits:
        pts += 25
        why.append("health: " + ", ".join(hits[:2]))
    mapped = next((m for m in MAPPED if m and re.search(r"\b" + re.escape(m) + r"\b", text)), None)
    if mapped:
        pts += 20
        why.append(f"on her map: {MAPPED[mapped]['name']}")
    elif item.get("map_boost"):  # found on the company's own page: the company is already on her map
        mapped = "(map)"
        pts += 20
        why.append("company on her map")
    city = next((c for c in CONFIG["commute_cities"] if c.lower() in text), None)
    if city:
        pts += 10
        why.append(f"near home: {city}")
    if any(k in text for k in ["remote", "hybrid"]):
        pts += 5
        why.append("remote / hybrid")
    signals = [s for s in CONFIG["signal_keywords"] if s.lower() in text]
    if signals and item["kind"] == "news":
        pts += 15
        why.append("signal: " + signals[0])
    israeli = re.search(r"\bisrael|\btel[ -]aviv|\bherzliya|\braanana|\bra'anana|\bpetah|\bpetach|\bkfar saba|\bhod hasharon|\bramat gan|\bnetanya|\brehovot|\bhaifa|\bjerusalem|\bירושלים|\bתל אביב", text)
    if item["kind"] in ("news", "post") and not mapped and not israeli:
        pts -= 60
        why.append("not about Israel")
    ex_text = item.get("title", "").lower() if item["kind"] == "job" else text
    if any(re.search(r"\b" + re.escape(k.lower()) + r"\b", ex_text) for k in CONFIG["exclude_keywords"]):
        pts -= 40
        why.append("seniority/role mismatch")
    # Only her sectors: healthtech, medtech, insurtech, biotech / life sciences / science
    if item["kind"] == "job":
        # judge the company's industry, the title and the company name; benefits boilerplate ("health insurance") must not count
        head = f"{item.get('title','')} {item.get('company','')} {item.get('industry','')}".lower()
        strong = len(STRONG_DOMAIN.findall(item.get("summary", "").lower()))
        in_domain = bool(DOMAIN.search(head)) or strong >= 3 or bool(mapped)
    else:
        in_domain = bool(DOMAIN.search(text)) or bool(mapped)
    if item["kind"] in ("job", "news") and not in_domain:
        # jobs outside her sectors stay visible (tagged, ranked lower); news outside her sectors is dropped
        pts -= 0 if item["kind"] == "job" else 80
        why.append("outside her sectors" if item.get("detail") or item["kind"] == "news" else "sector unknown")
    elif in_domain and item["kind"] == "job":
        why.append("sector ok")
    if item["kind"] == "news" and (NEWS_JUNK.search(f"{item.get('source','')} {item.get('title','')}") or NEWS_JUNK_EXTRA.search(item.get("title", ""))):
        pts -= 80
        why.append("stock-market noise")
    item["score"] = max(0, min(100, pts))
    item["why"] = "; ".join(why)
    return item


# ---------------- sources ----------------
# first run looks back a month, then a week
WINDOW = "r604800" if (OUT.exists() and json.loads(OUT.read_text() or "[]")) else "r2592000"


_LI_429 = {"n": 0}


def li_get(url):
    """LinkedIn guest search with a circuit breaker: after 6 rate-limit answers in a row, stop asking for this run."""
    if _LI_429["n"] >= 6:
        return None
    r = requests.get(url, headers=UA, timeout=20)
    if r.status_code in (429, 999):
        time.sleep(8)
        r = requests.get(url, headers=UA, timeout=20)
    if r.status_code in (429, 999):
        _LI_429["n"] += 1
        if _LI_429["n"] == 6:
            log("linkedin: rate-limited 6 times in a row, skipping the rest of LinkedIn for this run")
    else:
        _LI_429["n"] = 0
    return r


def linkedin_jobs():
    items, seen_links = [], set()
    pages = int(CONFIG.get("linkedin_pages", 3))
    for kw in CONFIG["linkedin_queries"]:
        for page in range(pages):
            url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
                   f"?keywords={quote_plus(kw)}&location=Israel&f_TPR={WINDOW}&start={page * 25}")
            try:
                r = li_get(url)
                if r is None:
                    return items
                if r.status_code != 200:
                    log("linkedin", kw, page, r.status_code)
                    break
            except Exception as e:
                log("linkedin error", kw, e)
                break
            soup = BeautifulSoup(r.text, "html.parser")
            cards = soup.select("li")
            if not cards:
                break
            for card in cards:
                a = card.select_one("a.base-card__full-link") or card.select_one("a")
                title = card.select_one(".base-search-card__title")
                comp = card.select_one(".base-search-card__subtitle")
                loc = card.select_one(".job-search-card__location")
                date = card.select_one("time")
                if not (a and title):
                    continue
                link = a.get("href", "").split("?")[0]
                if link in seen_links:
                    continue
                seen_links.add(link)
                items.append({
                    "id": item_id("li", link),
                    "kind": "job", "source": "LinkedIn",
                    "title": title.get_text(strip=True),
                    "company": comp.get_text(strip=True) if comp else "",
                    "location": loc.get_text(strip=True) if loc else "",
                    "date": date.get("datetime", "") if date else NOW.date().isoformat(),
                    "url": link, "query": kw,
                })
            time.sleep(1.5)
    # sector-first search: every senior posting in her sectors, the sector gate and title filter decide afterwards
    for term in CONFIG.get("linkedin_sector_queries", []):
        for page in range(int(CONFIG.get("linkedin_sector_pages", 6))):
            url = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
                   f"?keywords={quote_plus(term)}&location=Israel&f_E=4%2C5%2C6&f_TPR={WINDOW}&start={page * 25}")
            try:
                r = li_get(url)
                if r is None:
                    return items
                if r.status_code != 200:
                    break
            except Exception as e:
                log("linkedin sector error", term, e)
                break
            cards = BeautifulSoup(r.text, "html.parser").select("li")
            if not cards:
                break
            for card in cards:
                a = card.select_one("a.base-card__full-link") or card.select_one("a")
                title = card.select_one(".base-search-card__title")
                comp = card.select_one(".base-search-card__subtitle")
                loc = card.select_one(".job-search-card__location")
                date = card.select_one("time")
                if not (a and title):
                    continue
                link = a.get("href", "").split("?")[0]
                if link in seen_links:
                    continue
                seen_links.add(link)
                items.append({"id": item_id("li", link), "kind": "job", "source": "LinkedIn",
                              "title": title.get_text(strip=True), "company": comp.get_text(strip=True) if comp else "",
                              "location": loc.get_text(strip=True) if loc else "",
                              "date": date.get("datetime", "") if date else NOW.date().isoformat(), "url": link, "query": term})
            time.sleep(1.4)
    return items


def drushim_jobs():
    """Drushim is in Hebrew; its search page carries the job list in __NEXT_DATA__."""
    items = []
    hdr = {**UA, "Accept-Language": "he-IL,he;q=0.9"}
    for kw in CONFIG.get("drushim_queries", []):
        for page in (1, 2):
            url = "https://www.drushim.co.il/jobs/search/" + quote(kw) + "/" + ("" if page == 1 else f"?page={page}")
            try:
                r = requests.get(url, headers=hdr, timeout=25)
                if r.status_code != 200:
                    log("drushim", kw, r.status_code)
                    break
                m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
                if not m:
                    break
                qs = json.loads(m.group(1))["props"]["pageProps"]["dehydratedState"]["queries"]
            except Exception as e:
                log("drushim error", kw, e)
                break
            jobs = []
            for q in qs:
                data = (q.get("state") or {}).get("data")
                if isinstance(data, dict) and "pages" in data:
                    for pg in data["pages"]:
                        jobs += pg.get("jobs", [])
            if not jobs:
                break
            for j in jobs:
                items.append({"id": item_id("dr", str(j.get("id"))), "kind": "job", "source": "Drushim", "title": j.get("title", ""),
                              "company": j.get("companyName", ""), "location": j.get("city", "") or "Israel",
                              "summary": (j.get("description") or "")[:700], "industry": "", "detail": True,
                              "date": NOW.date().isoformat(), "url": f"https://www.drushim.co.il/job/{j.get('id')}/", "query": kw})
            time.sleep(1.5)
    return items


def secret_tlv_jobs():
    """Secret Tel Aviv job board (WordPress): its RSS feed lists the latest ~100 jobs with company and city."""
    import html as _h
    items = []
    try:
        r = requests.get("https://jobs.secrettelaviv.com/wpjobboard/xml/rss/", headers=UA, timeout=25)
        if r.status_code != 200:
            log("secrettelaviv", r.status_code)
            return items
        for blk in re.findall(r"<item>(.*?)</item>", r.text, re.S):
            def tag(n, b=blk):
                m = re.search(rf"<{n}>(.*?)</{n}>", b, re.S)
                return _h.unescape(re.sub(r"<!\[CDATA\[|\]\]>", "", m.group(1)).strip()) if m else ""
            cats = [_h.unescape(c) for c in re.findall(r"<category>(.*?)</category>", blk)]
            link = tag("link")
            items.append({"id": item_id("sta", link), "kind": "job", "source": "Secret Tel Aviv", "title": tag("title"), "company": tag("company_name"),
                          "location": (tag("company_city") or "Israel"), "summary": tag("description")[:700], "industry": ", ".join(cats), "detail": True,
                          "date": NOW.date().isoformat(), "url": link, "query": "rss"})
    except Exception as e:
        log("secrettelaviv error", e)
    return items


def techaviv_jobs():
    """Tech Aviv runs on Consider: read its CSRF token from the page, then page through the whole board (the search text is ignored by the API)
    and keep the jobs located in Israel."""
    items = []
    try:
        ses = requests.Session()
        ses.headers.update(UA)
        home = ses.get("https://jobs.techaviv.com/jobs", timeout=25)
        m = re.search(r'csrfToken":"([^"]+)"', home.text)
        if not m:
            log("techaviv: no csrf token")
            return items
        hdr = {"x-csrf-token": m.group(1), "Content-Type": "application/json", "Origin": "https://jobs.techaviv.com", "Referer": "https://jobs.techaviv.com/jobs"}
        seq, size, seen, total_seen = None, 100, set(), 0
        for page in range(80):
            meta = {"size": size}
            if seq:
                meta["sequence"] = seq
            body = {"meta": meta, "board": {"id": "techaviv", "isParent": True}, "query": {"promoted": False}}
            r = ses.post("https://jobs.techaviv.com/api-boards/search-jobs", json=body, headers=hdr, timeout=40)
            if r.status_code != 200:
                log("techaviv", page, r.status_code, r.text[:300])
                if page == 0 and size > 20:
                    size = 20
                    continue
                break
            data = r.json()
            jobs = data.get("jobs") or []
            seq = (data.get("meta") or {}).get("sequence")
            total_seen += len(jobs)
            for j in jobs:
                jid = str(j.get("jobId") or j.get("url") or j.get("title"))
                locs = [l if isinstance(l, str) else (l.get("label") or l.get("name") or "") for l in (j.get("locations") or [])]
                loc = ", ".join(locs)[:80]
                if jid in seen or not re.search(r"israel|tel[ -]aviv|herzliya|ramat gan|petah|haifa|jerusalem|netanya|raanana|ra'anana|rehovot|kfar saba|hod hasharon|yokneam|rosh ha'?ayin|holon|bnei brak|modi'?in|caesarea|lod\b|ness ziona", loc.lower()):
                    continue
                seen.add(jid)
                inds = [x.get("label", "") for x in (j.get("markets") or []) if isinstance(x, dict)]
                items.append({"id": item_id("ta", jid), "kind": "job", "source": "Tech Aviv", "title": j.get("title", ""), "company": j.get("companyName", ""),
                              "location": loc or "Israel", "summary": "", "industry": ", ".join(inds)[:120], "detail": False,
                              "date": (j.get("timeStamp") or "")[:10] or NOW.date().isoformat(), "url": j.get("url") or j.get("applyUrl") or "https://jobs.techaviv.com/jobs", "query": "techaviv"})
            if len(jobs) < size or not seq:
                break
            time.sleep(0.5)
        log(f"techaviv: read {total_seen} jobs, kept {len(items)} in Israel")
    except Exception as e:
        log("techaviv error", e)
    return items


def google_news():
    items = []
    queries = list(CONFIG["news_queries"])
    # one query per mapped company, in batches to stay light
    names = [c["name"] for c in COMPANIES if c.get("confidence") != "Low"]
    for i in range(0, len(names), 6):
        queries.append(" OR ".join(f'"{n}"' for n in names[i:i + 6]))
    for q in queries:
        url = f"https://news.google.com/rss/search?q={quote_plus(q + ' when:7d')}&hl=en-IL&gl=IL&ceid=IL:en"
        try:
            feed = feedparser.parse(requests.get(url, headers=UA, timeout=20).content)
        except Exception as e:
            log("news error", q, e)
            continue
        for e in feed.entries[:15]:
            published = e.get("published_parsed")
            date = datetime(*published[:6]).date().isoformat() if published else NOW.date().isoformat()
            items.append({
                "id": item_id("gn", e.get("title", "")),
                "kind": "news", "source": e.get("source", {}).get("title", "Google News"),
                "title": e.get("title", ""), "company": "", "location": "",
                "summary": BeautifulSoup(e.get("summary", ""), "html.parser").get_text(" ", strip=True)[:300],
                "date": date, "url": e.get("link", ""), "query": q,
            })
        time.sleep(1)
    return items


def ats_boards():
    items = []
    for b in CONFIG.get("greenhouse_boards", []):
        try:
            data = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{b['slug']}/jobs", timeout=20).json()
            for j in data.get("jobs", []):
                items.append({"id": item_id("gh", str(j["id"])), "kind": "job", "source": "Greenhouse",
                              "title": j["title"], "company": b["company"],
                              "location": (j.get("location") or {}).get("name", ""),
                              "date": (j.get("updated_at") or "")[:10], "url": j["absolute_url"]})
        except Exception as e:
            log("greenhouse error", b, e)
    for b in CONFIG.get("lever_boards", []):
        try:
            for j in requests.get(f"https://api.lever.co/v0/postings/{b['slug']}?mode=json", timeout=20).json():
                items.append({"id": item_id("lv", j["id"]), "kind": "job", "source": "Lever",
                              "title": j["text"], "company": b["company"],
                              "location": (j.get("categories") or {}).get("location", ""),
                              "date": datetime.fromtimestamp(j.get("createdAt", 0) / 1000, timezone.utc).date().isoformat(),
                              "url": j["hostedUrl"]})
        except Exception as e:
            log("lever error", b, e)
    return items


def apify_posts():
    token, actor = os.environ.get("APIFY_TOKEN"), CONFIG.get("apify_posts_actor")
    if not (token and actor):
        log("apify: skipped (no token or actor configured)")
        return []
    items = []
    try:
        r = requests.post(
            f"https://api.apify.com/v2/acts/{actor.replace('/', '~')}/run-sync-get-dataset-items?token={token}",
            json=CONFIG.get("apify_posts_input", {}), timeout=300)
        if not r.ok:
            log("apify http", r.status_code, r.text[:200])
        for p in r.json() if r.ok else []:
            if p.get("type", "post") != "post":
                continue
            text = p.get("content") or p.get("text") or ""
            url = p.get("linkedinUrl") or p.get("url") or ""
            author = p.get("author") if isinstance(p.get("author"), dict) else {}
            posted = p.get("postedAt")
            date = (posted.get("date") if isinstance(posted, dict) else posted or NOW.isoformat())[:10]
            items.append({"id": item_id("ap", url or text[:80]), "kind": "post", "source": "LinkedIn post",
                          "title": text[:140].replace("\n", " "), "summary": text[:600],
                          "company": author.get("name", ""), "location": author.get("info", ""),
                          "date": date, "url": url})
    except Exception as e:
        log("apify error", e)
    return items


# ---------------- merge ----------------
CACHE = ROOT / "data" / "job_cache.json"
KEEP_FIELDS = ("id", "kind", "source", "title", "company", "location", "date", "url", "industry", "summary", "detail", "found", "map_boost", "query")


def compact(it):
    d = {k: it.get(k) for k in KEEP_FIELDS if it.get(k) not in (None, "")}
    d["summary"] = (d.get("summary") or "")[:500]
    return d


def atomic_write(path, text):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def cache_load():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    except Exception as e:
        log("cache unreadable", e)
        return {}


def cache_save(cache):
    cutoff = (NOW - timedelta(days=90)).date().isoformat()
    kept = {k: v for k, v in cache.items() if (v.get("found") or "9999") >= cutoff}
    if len(kept) > 9000:
        kept = dict(sorted(kept.items(), key=lambda kv: kv[1].get("found", ""), reverse=True)[:9000])
    cache.clear()
    cache.update(kept)
    atomic_write(CACHE, json.dumps(cache, ensure_ascii=False))


def cache_add(cache, it):
    if it["id"] not in cache:
        it.setdefault("found", NOW.date().isoformat())
        cache[it["id"]] = compact(it)
        return True
    return False


def rebuild_radar(cache):
    """The Radar is a view of the cache: rescored with the current rules, so changing a rule never needs a new crawl."""
    keep_after = (NOW - timedelta(days=60)).date().isoformat()
    mins = CONFIG.get("min_score", {})
    out = []
    for it in cache.values():
        if (it.get("found") or "9999") < keep_after:
            continue
        x = dict(it)
        score(x)
        if x.get("score", 0) >= mins.get(x["kind"], 40):
            out.append(x)
    out.sort(key=lambda i: (i.get("found", ""), i.get("score", 0)), reverse=True)
    return out


def publish_radar(cache):
    radar = rebuild_radar(cache)
    try:
        existing = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else []
    except Exception:
        existing = []
    if not radar and existing:
        log("the new Radar would be empty: keeping the existing one")
        return len(existing)
    atomic_write(OUT, json.dumps(radar, ensure_ascii=False, indent=1))
    log(f"radar published: {len(radar)} items (cache holds {len(cache)})")
    return len(radar)


def main(mode="full"):
    cache = cache_load()
    if not cache:  # first run with a cache: keep everything the Radar already knew
        seeds = []
        for f in (OUT, ROOT / "data" / "raw" / "radar_scored.json"):
            try:
                seeds += json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
            except Exception:
                pass
        for it in seeds:
            it.setdefault("found", NOW.date().isoformat())
            cache_add(cache, it)
        log(f"cache seeded with {len(cache)} items from the previous Radar")
    if mode == "rescore":
        cache_save(cache)
        publish_radar(cache)
        return
    JOB_SOURCES = (linkedin_jobs, drushim_jobs, secret_tlv_jobs, techaviv_jobs, ats_boards)
    NEWS_SOURCES = (google_news, apify_posts)
    sources = {"jobs": JOB_SOURCES, "news": NEWS_SOURCES}.get(mode, JOB_SOURCES + NEWS_SOURCES)
    log("mode:", mode, "sources:", [f.__name__ for f in sources])

    def run(fn):
        t0 = time.time()
        try:
            got = fn()
        except Exception as e:
            log(f"{fn.__name__} failed: {e}")
            got = []
        log(f"{fn.__name__}: {len(got)} items in {time.time() - t0:.0f}s")
        return got

    # the sources talk to different sites, so they run side by side instead of one after the other
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(sources)) as ex:
        results = list(ex.map(run, sources))
    fetched = 0
    for got in results:
        for it in got:
            if it["id"] in cache:
                continue
            it["found"] = NOW.date().isoformat()
            if it["kind"] == "job" and fetched < 150 and title_match(it):
                job_details(it)
                fetched += 1
                time.sleep(0.6)
            cache_add(cache, it)
        cache_save(cache)
    log("details:", STATS)
    publish_radar(cache)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "full")
