# Columbia Heights + SMD 1A06 News Widget

A two-tab news widget for anthonythomasdavisanc.com:

- **Columbia Heights**: recent neighborhood headlines from Google News, PoPville, Washington City Paper and ANC 1A.
- **SMD 1A06**: news that mentions 1A06 landmarks, plus what's happening on the blocks from DC open data: 311 requests this week, major building permits (last 30 days) and new business licenses (last 60 days).

## How it works

```
GitHub Actions (every 3 hours)
  └─ build_feed.py ── RSS feeds + DC GIS ──► docs/news.json ──► GitHub Pages
                                                                    │
Squarespace Code Block (widget/squarespace-code-block.html) ◄──────┘ reads news.json
```

Visitors' browsers never contact the news sites or DC GIS directly. They load one small JSON file from GitHub Pages, so the browser's cross-site restrictions don't apply. If a source is down, the widget keeps showing that section's last good data and labels it as not refreshed.

**SMD filtering:** the script pulls the official 1A06 boundary (DC GIS, *Single Member District – 2023*) and keeps only the 311 requests, permits and business licenses that fall inside it.

---

## Setup (about 15 minutes, one time)

### 1. Create the GitHub repository
1. Sign in at github.com and create a **public** repository named `ch-news-widget`. (On a free account, GitHub Pages requires a public repository.)
2. Upload everything in this folder, including the hidden `.github` folder. If the web uploader skips `.github`, create the file `.github/workflows/build-feed.yml` by hand and paste in its contents.

### 2. Turn on Pages and give the workflow permission to save
1. Go to **Settings → Pages**. Under *Build and deployment → Source*, choose **GitHub Actions**.
2. Go to **Settings → Actions → General → Workflow permissions** and choose **Read and write permissions**. Save.

### 3. Run it the first time
1. Open the **Actions** tab, select **Build Columbia Heights news feed**, then click **Run workflow**.
2. When it finishes (about 1 minute), open `https://YOUR-USERNAME.github.io/ch-news-widget/news.json`. You should see the data.
3. Read the log for the **Build news.json** step. Each section prints `ok` or `FAILED — reason`.

After that it runs automatically every 3 hours. To refresh right away (for example, after a big announcement), click **Run workflow** again.

### 4. Add the widget to Squarespace
1. Open the page you want (the Newsroom is a natural home), then click **Edit → + Add Block → Code**.
2. Paste in the entire contents of `widget/squarespace-code-block.html`.
3. On the first `<div>`, replace `YOUR-GITHUB-USERNAME` in `data-feed="…"` with your GitHub username.
4. Optional: set `--chnw-accent` to your site's accent color. The default is navy, `#1f3a5f`.
5. Turn **Display Source** off and save. The widget uses your site's fonts automatically.

You can place it on more than one page, but only one copy per page.

---

## Customizing (edit `config.json`; changes take effect on the next run)

| Setting | What it does |
|---|---|
| `news.google_news_queries` | Google News searches. Add one, for example `"Columbia Heights" ANC`. |
| `news.direct_feeds` | RSS feeds from specific outlets. Their items appear only if they mention a `must_mention` term. |
| `news.exclude_if_mentions` | Filters out the other Columbia Heights (Minnesota). Add terms here if anything slips through. |
| `news.smd_keywords` | Headlines that mention any of these get a **1A06** badge and also appear on the SMD tab. |
| `permits.include_subtypes` | Which permit types count as "major". Minor electrical, plumbing and other postcard permits are left out. |
| `service_requests.window_days` | The 311 window. The default is 7 days. |
| `businesses.max_age_days` | How far back to look for new business licenses. |

---

## Default choices you may want to revisit

- **No article text.** The widget shows only the headline, outlet and date, each linking to the original article.
- **311 and business licenses are shown to the block** ("1300 block of Kenyon St NW"), not the exact address, so the widget doesn't point at a neighbor's house. Permits show the full address because they are posted publicly on site.
- **No crime data** is included.
- **Disclaimer.** The footer notes that headlines are gathered automatically and don't reflect your views or ANC 1A's.
- **Your name is not a keyword.** Stories about you will show up in the Columbia Heights tab only if they also mention Columbia Heights. Add `"Thomas-Davis"` to `smd_keywords` if you want them flagged.

---

## Upkeep and troubleshooting

- **Inactivity pause.** GitHub pauses scheduled workflows in public repositories after 60 days without activity. The workflow commits `news.json` whenever the data changes, which keeps the repository active. If it ever pauses, the Actions tab shows a banner with an **Enable** button.
- **One section shows "couldn't refresh".** That source failed on the last run. Check the Actions log. The rest of the widget keeps updating.
- **"Neighborhood news is unavailable".** The widget couldn't load `news.json`. Check the `data-feed` URL and confirm that Pages is enabled.
- **Boundaries change** (2032 redistricting). In `build_feed.py`, update `SMD_LAYER` to the new boundary layer.
- **Offline test:** run `python tests/make_fixtures.py && python build_feed.py --fixtures tests/fixtures --out /tmp/test.json`. This uses fake data only.

### Data sources
- 311: DC GIS `DCGIS_DATA/ServiceRequests/FeatureServer/13` (All Service Requests – Last 90 Days), from OUC
- Building permits: `FEEDS/DCRA/FeatureServer/4` (Building Permits – Last 30 Days), from DOB
- Business licenses: `FEEDS/DCRA/FeatureServer/13` (Basic Business License Points), from DLCP
- SMD boundary: `DCGIS_DATA/Administrative_Other_Boundaries/MapServer/55` (Single Member District – 2023)

---

## In the News (stories that quote or mention the Commissioner)

`build_mentions.py` runs right after the neighborhood feed, every 3 hours, and writes `docs/mentions.json`. The Newsroom code block (`widget/newsroom-in-the-news.html`) reads it.

**How stories are found and checked**
1. Google News searches for his name (`mentions.google_news_queries`), plus the outlet feeds already listed under `news.direct_feeds` and `mentions.extra_feeds`.
2. Each new story is opened and read. It is kept only if it names him **and** mentions his role or neighborhood (`context_words`, such as ANC, Commissioner, Columbia Heights). That keeps out other people with the same name.
3. If a quotation in the story is attributed to him ("…," Thomas-Davis said), the story is marked **Quoted** and his words are saved (up to 35 words). Otherwise it is marked **Mentioned**.
4. Paywalled stories that can't be opened are kept as **Mentioned**, based on the search result, and are re-checked up to 3 times.

`mentions.json` is an archive: stories stay even after Google stops listing them, so the page builds up over time.

| Setting (`config.json` → `mentions`) | What it does |
|---|---|
| `include_mentions` | `true` shows Quoted and Mentioned stories. `false` shows Quoted only. |
| `hide_urls` | Story links to leave off the page (a wrong match, or a story you'd rather not feature). |
| `manual` | Stories to add by hand, for example a TV interview: `{"title": "…", "url": "https://…", "source": "WJLA", "published": "2025-09-24", "quote": "optional"}` |
| `google_news_queries` | The searches. Add a variation if a story is missed. |
| `extra_feeds` | More outlet RSS feeds to scan for his name. |
| `quote_max_words` | Longest quote excerpt shown. |

**Add to the Newsroom:** paste `widget/newsroom-in-the-news.html` into one Code Block on the Newsroom page and turn off Display Source.

---

## Today in Columbia Heights (live city status)

```
GitHub Actions (update-status.yml, twice an hour)
  └─ build_status.py ── DPW, Mayor and DCPS newsroom feeds,
                         AlertDC's alert list and cold.dc.gov ──► docs/status.json
Squarespace Code Block (widget/today-in-columbia-heights.html) reads status.json and National Weather Service alerts
```

- Heat and cold alerts come from AlertDC's public alert list (trainingtrack.hsema.dc.gov, linked from dc.gov/rss), then the "Current Alert Status" line on cold.dc.gov, then newsroom notices. An alert shows on each day its hours touch and drops off once it ends. Alert times are saved in `alert_windows` in status.json, because AlertDC lists only its last 20 messages. If either page is down, the saved alerts are used.
- A change is used only when a city notice states both the change and its date. Everything else falls back to the published calendar in the block.
- The first four services that apply that day show up front; the rest are under **More services**. Change the order with `ORDER` in the block.
- Leaf collection shows live progress for the blocks inside SMD 1A06 (Section C), from the city dataset behind DPW's Leaf Tracker. Start dates come from dpw.dc.gov/leaf.
- Seasonal rows (street sweeping, holiday trees, leaves) appear only inside the dates in `SEASONS`.
- Turned off for now: Metro, benefits centers and ANC 1A meetings. Add `'metro'`, `'benefits'` or `'anc'` back to `ORDER` in the block to show them. Metro also needs a free key from developer.wmata.com saved as the repository secret `WMATA_KEY`, and these lines under "Read city notices" in `update-status.yml`:
  ```
  env:
    WMATA_KEY: ${{ secrets.WMATA_KEY }}
  ```
- To refresh right away: **Actions → Update city status → Run workflow**.
- To correct something by hand: add a line to `CHANGES` in the Squarespace block. It overrides the live feed.
- Once a year: add new holidays and school dates to the block.
- `python tests/test_status.py` checks the reader against wording from past DC notices.
