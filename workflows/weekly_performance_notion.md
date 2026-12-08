# Workflow: Weekly Performance Report (Ad APIs -> Notion)

## Objective

Collect campaign-level data for a reporting week directly from the Meta, Google and Amazon ad APIs and from Shopify, calculate the conversion-campaign KPIs, and create a Notion page that follows the Performance Team Weekly Report template (WK8-9 format, excluding Promo Performance Comparison).

**Auto-filled**: OKR table rows for ROAS and CAC (conversion campaigns), Key Performance Metrics bullets (Total Ad Spend, Revenue, Conversion Campaign ROAS, Traffic Campaign Avg CPC, CAC, campaigns launched), Ad Spend Breakdown, Top/Bottom 5 campaign tables and Newly Added Campaigns.

**Left as placeholders**: Conversion Rate and Email Click-through Rate (`[TBD]`), the Email Open Rate and other manual OKR rows, Traffic Mix by Channel, and Sections 1, 3, 4 and 5.

**Scope**: Meta, Google and Amazon campaigns. Amazon Ads excludes Grosmimi (classified by campaign name).

---

## Prerequisites

### .env Required Keys

Set these in `.env` (names only, never commit values):

- Notion: `NOTION_API_TOKEN`
- Meta: `META_ACCESS_TOKEN`, `META_AD_ACCOUNT_ID`
- Google Ads: `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET`, `GOOGLE_ADS_REFRESH_TOKEN` (`GOOGLE_ADS_LOGIN_CUSTOMER_ID` has a default)
- Amazon Ads: `AMZ_ADS_CLIENT_ID`, `AMZ_ADS_CLIENT_SECRET`, `AMZ_ADS_REFRESH_TOKEN` (without them the Amazon step is skipped)
- Shopify: `SHOPIFY_SHOP`, `SHOPIFY_ACCESS_TOKEN`

The target Notion database ID is fixed in the script (`NOTION_DB`). The integration must be connected to that database.

---

## How to Run

The week runs Friday to Thursday (PST). The WK number is the ISO week of the ending Thursday. For example, WK10 is 2026-02-27 (Fri) to 2026-03-05 (Thu). The previous week is collected the same way for the "Last Week" comparison.

### Step 1: Dry Run (Verify Numbers)

```bash
python tools/weekly_performance_notion.py --week WK11 --dry-run
```

Collects Meta, Google, Amazon and Shopify data for this week and the previous week, and saves the raw data to `.tmp/wk11_raw_data.json`. It does not create a Notion page.

### Step 2: Create Notion Page

```bash
python tools/weekly_performance_notion.py --week WK11
```

Creates the page `[WK11] - Performance Team Weekly Report` in the Notion database. To replace an older page, add `--archive-page <page_id>`, which archives that page first.

For an arbitrary date range, pass the range and a label:

```bash
python tools/weekly_performance_notion.py --start 2026-03-06 --end 2026-03-12 --label WK11
```

Add `--skip-amazon` to skip Amazon Ads collection.

---

## Metric Definitions

| Metric | Formula | Source |
|--------|---------|--------|
| Total Ad Spend | Meta spend + Google spend + Amazon spend (excl. Grosmimi) | Ad APIs |
| Revenue Generated | Shopify total sales for the week | Shopify |
| ROAS (Conversion Campaigns) | Conversion value / spend, conversion campaigns only | Ad APIs |
| CAC (Conversion Campaigns) | Conversion campaign spend / Shopify orders | Ad APIs + Shopify |
| Traffic Campaign Avg CPC | Traffic campaign spend / clicks | Ad APIs |

Campaign type comes from the campaign name: names containing `cvr`, `conversion`, `pmax` or `performance max` are conversion campaigns, and names containing `traffic` or `awareness` are traffic campaigns. Brand comes from the campaign name (landing page URL as a fallback for Meta).

---

## OKR Targets

The targets are written directly in `build_page()` in the script (ROAS 3.0, CAC $25). Update them there each quarter.

**Status Logic**:
- ROAS: Green at or above the target, Yellow at or above 80% of the target, Red below that.
- CAC (lower is better): Green at or below the target, Yellow up to 120% of the target, Red above that.

---

## Notion Page Structure

| Section | Content | Auto-filled? |
|---------|---------|:---:|
| 1. Focus Areas | Primary focus, campaigns, time allocation | No (placeholder) |
| 2. Results (OKRs) | OKR table, KPM bullets, spend breakdown, Top/Bottom 5 campaign tables, new campaigns | **Yes** (except Conversion Rate, Email, Traffic Mix) |
| 3. Issues | Challenges, blockers, resource needs | No (placeholder) |
| 4. Problem Solving | Solutions, learnings, best practices | No (placeholder) |
| 5. Next Week | Planned tasks, KR focus, support needed | No (placeholder) |

---

## Troubleshooting

- **Zero or missing platform data**: Check the matching credentials in `.env`. A missing Amazon or Shopify credential prints a skip message and returns no data.
- **Notion 401**: Check `NOTION_API_TOKEN` in `.env`
- **Notion 404**: Ensure the integration is connected to the database
- **Week format error**: Use the `WKnn` format (for example `WK11`) with `--week`, or pass `--start` and `--end` as `YYYY-MM-DD`.
