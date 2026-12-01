# UW–Madison Dining Menu Feed

This repository fetches dinner menus every day and lunch menus on Fridays and weekends for locations published by UW–Madison Housing Dining in Nutrislice. It uses the public JSON API directly; it does not require an account, paid API, or always-on computer.

## Run locally

Requires Python 3.9+ (no third-party packages):

```bash
python fetch_menus.py
```

By default it fetches today plus the next seven calendar days in `America/Chicago`: Dinner every day, plus Lunch on Fridays, Saturdays, and Sundays. For a reproducible historical/future check:

```bash
python fetch_menus.py --start-date 2026-12-01
```

The script retries failed requests, validates exact returned dates and meal types, distinguishes closed / unpublished / no-menu / fetch-error states, and records the API's last-update timestamp. It writes a latest JSON and Markdown snapshot plus one archived JSON file per local date under `data/history/`. Each date archive contains all locations' lunch and dinner menus selected for that date; a second run the same day refreshes that day's archive. A failed run does not replace old snapshots; partial failures are labeled in the new snapshot and reported to the workflow log.

To flag favorite dishes, add their exact names to `favorites.json`. The output adds `favorite_matches` in JSON and a Favorite dish alerts section in Markdown. Matching ignores capitalization and repeated whitespace but is exact on the dish name to avoid noisy false matches. No dishes are configured by default. This generates an alert feed; sending a push notification or email requires choosing and connecting a notification channel.

## GitHub deployment

1. Create a **public** GitHub repository and upload/push the files in this project directory, preserving `.github/workflows/dining-menus.yml`.
2. In **Settings → Actions → General → Workflow permissions**, allow workflows to write to the repository if organization defaults block `contents: write`.
3. In **Actions**, enable the workflow and run it once with **Run workflow**. Scheduled workflows run only from the repository's default branch.
4. Each scheduled run commits the updated latest files and appends an immutable history JSON. The workflow runs at 10:00 AM and 4:30 PM `America/Chicago`; GitHub supports timezone-aware schedules, including DST.
5. Use the stable raw URL below (no Pages configuration needed). To publish through GitHub Pages instead, add a Pages artifact/deploy workflow and select **Settings → Pages → Build and deployment → GitHub Actions**.

The public read URLs for this deployment are:

- JSON: `https://raw.githubusercontent.com/timoxxxy/uw-madison-dining-menus/main/data/latest.json`
- Markdown: `https://raw.githubusercontent.com/timoxxxy/uw-madison-dining-menus/main/data/latest.md`
- Daily history files: `https://github.com/timoxxxy/uw-madison-dining-menus/tree/main/data/history`

These are stable paths, but GitHub's raw content CDN may briefly serve a cached response after a commit. The JSON `generated_at`, `last_successful_update`, and per-menu `source_last_updated` fields expose freshness. Check for a current Chicago date and `available` status before using a menu for today's recommendation.

## Data and limitations

- `locations` are discovered from `/menu/api/schools/`; dinner menu type is discovered per location. No location names are hard-coded.
- API menu calls use the full menu endpoint URL template returned by that location's public metadata. They return a week of daily records; the script selects exact requested dates and never substitutes a neighboring date.
- Nutrition and serving size fields are copied only when present. `allergens` is `null`: the API records examined expose dietary/highlight icons but no explicit allergen list for foods. Dietary icons are included separately and are not interpreted as allergens.
- Nutrislice's current-day `operating_status` describes current operating state, not a requested future or historical date, so closure status comes from the date-specific Dinner weekday schedule and whether a menu is returned. Special holiday overrides may not be represented consistently in the API; check the official page if a closure exception is suspected.
- API menus can be unpublished, incomplete, or changed by Dining after a fetch. The source timestamp is retained, and scheduled Actions can start late during GitHub load. The workflow does not claim a successful refresh when all menu requests fail.

## Verified source endpoints

- Public locations and schedules: `https://wisc-housingdining.api.nutrislice.com/menu/api/schools/`
- Full Dinner week for a location: `https://wisc-housingdining.api.nutrislice.com/menu/api/weeks/school/{school_id}/menu-type/{dinner_menu_type_id}/{year}/{month}/{day}/`
- A compact per-day digest is also published at `https://wisc-housingdining.api.nutrislice.com/menu/api/digest/school/{school_slug}/menu-type/dinner/date/{year}/{month}/{day}`; use the full endpoint for nutrition details.
- Official menu web app: <https://wisc-housingdining.nutrislice.com/menu>

