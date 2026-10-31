"""Which other job platforms answer from a GitHub runner? Writes status + a short fingerprint of each page."""
import re, sys, time
import requests
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}
URLS = {
    "indeed_il": "https://il.indeed.com/jobs?q=chief+of+staff&l=Israel",
    "glassdoor": "https://www.glassdoor.com/Job/israel-chief-of-staff-jobs-SRCH_IL.0,6_IN119_KO7,20.htm",
    "alljobs": "https://www.alljobs.co.il/SearchResultsGuest.aspx?page=1&position=&type=&freetxt=chief+of+staff&city=&region=",
    "drushim": "https://www.drushim.co.il/jobs/search/chief%20of%20staff/",
    "jobmaster": "https://www.jobmaster.co.il/jobs/?q=chief+of+staff",
    "ziprecruiter": "https://www.ziprecruiter.com/jobs-search?search=chief+of+staff&location=Israel",
    "comeet_home": "https://www.comeet.com/jobs",
    "startupnation": "https://finder.startupnationcentral.org/",
    "linkedin_search": "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?keywords=chief+of+staff&location=Israel&start=0",
    "wellfound": "https://wellfound.com/role/l/chief-of-staff/israel",
    "jobs_ctech": "https://www.calcalistech.com/ctech/jobs",
    "remoteok": "https://remoteok.com/api",
    "greenhouse_api": "https://boards-api.greenhouse.io/v1/boards/lemonade/jobs",
    "lever_api": "https://api.lever.co/v0/postings/palantir?mode=json&limit=1",
}
import os
os.makedirs("data/raw/samples", exist_ok=True)
for name, url in URLS.items():
    try:
        r = requests.get(url, headers=UA, timeout=20)
        body = r.text[:100000]
        if name in ("alljobs", "drushim", "jobmaster", "wellfound", "remoteok", "comeet_home"):
            open(f"data/raw/samples/{name}.html", "w", encoding="utf-8").write(r.text[:220000])
        flags = [k for k in ("captcha", "cloudflare", "just a moment", "access denied", "robot", "px-captcha", "enable javascript") if k in body.lower()]
        n_jobs = len(re.findall(r"job", body, re.I))
        print(f"{name}: status={r.status_code} bytes={len(r.content)} job-mentions={n_jobs} flags={flags}")
    except Exception as e:
        print(f"{name}: ERROR {type(e).__name__} {str(e)[:100]}")
    time.sleep(1)
