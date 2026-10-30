# Lydia Job Radar

A job-search companion for Lydia Katz: healthtech strategy and operations leader, targeting COO / Chief of Staff / BizOps roles in startups, platform or venture roles in VCs, and fractional strategy work.

## What it will do

1. **Daily radar**: new jobs, funding rounds, FDA milestones, new CEOs, LinkedIn hiring posts, press articles (Calcalist, The Marker, Globes, Geektime, NoCamels). Each item is scored with a short "why you" line.
2. **Company explorer**: healthtech companies within ~30 min of Tzahala (Tel Aviv, Ramat HaChayal, Herzliya, Ramat Gan, Petah Tikva, Hod HaSharon, Ra'anana, Kfar Saba, Rosh HaAyin, Airport City) plus remote/hybrid. Flags companies with no business leader next to the CEO.
3. **VC explorer**: health-focused funds, their portfolio, team, and openings. Linked to the companies.
4. **Network map**: warm intro paths from her LinkedIn connections export.
5. **Outreach helper**: cold email drafts based on a real signal and her background.
6. **Pipeline**: status, notes, follow-up dates.
7. **Headhunters** in health and executive search.

## Principles

- Free first. Pay for data only after free results prove value.
- Lydia owns everything: the Google Sheet (data) and this repo (code). It will be transferred to her account.
- Never use her personal LinkedIn session for scraping (account ban risk).

## Data

- `data/vcs.csv`: health VCs (batch 1, to review)
- `data/companies.csv`: companies (batch 1, to review)

Columns marked "To check" still need verification. `confidence` says how much to trust a row (High / Medium / Low).

## Status

- [x] Step 1: map batch 1 (20 VCs, 23 companies)
- [ ] Review batch 1 with Dany
- [ ] Expand the map
- [ ] Daily refresh (GitHub Actions)
- [ ] Web interface (filters, status, notes)
- [ ] LinkedIn connections import
- [ ] Transfer to Lydia
