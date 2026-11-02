"""Probe Israeli job boards (Secret Tel Aviv, Tech Aviv/Consider, Janglo): status + saved samples to build parsers."""
import os, json, re, requests
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"}
os.makedirs("data/raw/samples", exist_ok=True)
def save(name, text): open(f"data/raw/samples/{name}", "w", encoding="utf-8").write(text[:250000])
GETS = {
    "sta_home.html": "https://jobs.secrettelaviv.com/",
    "sta_search.html": "https://jobs.secrettelaviv.com/?s=operations",
    "sta_page2.html": "https://jobs.secrettelaviv.com/page/2/",
    "sta_rss.xml": "https://jobs.secrettelaviv.com/wpjobboard/xml/rss/",
    "sta_job.html": "https://jobs.secrettelaviv.com/job/director-of-business-commercial-finance/",
    "techaviv_jobs.html": "https://jobs.techaviv.com/jobs",
    "techaviv_q.html": "https://jobs.techaviv.com/jobs?q=chief+of+staff",
    "janglo_jobs.html": "https://www.janglo.net/jobs",
    "janglo_mgmt.html": "https://www.janglo.net/jobs?category=management",
    "shushu.html": "https://shushu.sh/",
}
for f, u in GETS.items():
    try:
        r = requests.get(u, headers=UA, timeout=25); save(f, r.text)
        print(f"{f}: {r.status_code} {len(r.content)} bytes, job-links={len(re.findall(r'/job/|/item/|/jobs/', r.text))}")
    except Exception as e:
        print(f"{f}: ERROR {type(e).__name__} {str(e)[:100]}")
# Consider job boards expose a JSON search endpoint
for slug in ("tech-aviv", "techaviv"):
    body = {"meta": {"size": 20}, "board": {"id": slug, "isParentBoard": True}, "query": {"promoted": False, "query": "chief of staff"}}
    try:
        r = requests.post("https://jobs.techaviv.com/api-boards/search-jobs", json=body, headers={**UA, "Content-Type": "application/json"}, timeout=25)
        save(f"techaviv_api_{slug}.json", r.text); print(f"consider api {slug}: {r.status_code} {len(r.content)} bytes {r.text[:300]!r}")
    except Exception as e:
        print(f"consider api {slug}: ERROR {type(e).__name__} {str(e)[:100]}")

# --- Tech Aviv (Consider) with the CSRF token: try body variants ---
ses = requests.Session(); ses.headers.update(UA)
home = ses.get("https://jobs.techaviv.com/jobs", timeout=25)
tok = re.search(r'csrfToken":"([^"]+)"', home.text).group(1)
H = {"x-csrf-token": tok, "Content-Type": "application/json", "Origin": "https://jobs.techaviv.com", "Referer": "https://jobs.techaviv.com/jobs"}
VARIANTS = {
    "A": {"meta": {"size": 5}, "board": {"id": "techaviv", "isParent": True}, "query": {"promoted": False, "query": "chief of staff"}},
    "B": {"meta": {"size": 5}, "board": {"id": "techaviv", "isParent": True}, "query": {"query": "chief of staff"}},
    "C": {"meta": {"size": 5}, "board": {"id": "techaviv", "isParent": True}, "query": {"promoted": False}},
    "D": {"meta": {"size": 5}, "board": {"id": "techaviv", "isParentBoard": True}, "query": {"query": "chief of staff"}},
}
for k, body in VARIANTS.items():
    r = ses.post("https://jobs.techaviv.com/api-boards/search-jobs", json=body, headers=H, timeout=25)
    save(f"techaviv_variant_{k}.json", r.text)
    print(f"variant {k}: {r.status_code} {len(r.text)} bytes {r.text[:400]!r}")
