# Top rated on Netflix & HBO Max (Denmark)

A static web app that lists the top 20 movies or series currently on **Netflix** and **HBO Max** in Denmark. You can filter by genre and rank by:

- **IMDb** rating
- **Rotten Tomatoes audience** score
- **Rotten Tomatoes critics** score (Tomatometer)
- **Average of all three** (IMDb × 10, RT critics and RT audience, each on 0–100)

There are also filters for service, minimum IMDb votes, release year and an excluded genre. All filters are saved in the URL, so you can bookmark a view.

## How it works

| Part | What it does |
|---|---|
| `scripts/fetch_data.py` | Fetches the Danish Netflix and HBO Max catalogues, with genres, IMDb scores/votes and the Tomatometer, from the JustWatch API. It then adds RT audience scores from the [MDBList](https://mdblist.com) API and writes `docs/data.json`. Uses only the Python standard library. |
| `docs/index.html` | The web app: one HTML file with no build step, served by GitHub Pages. |
| `.github/workflows/update-data.yml` | Runs the fetcher every day and commits the refreshed data. |
| `data/rt_audience_cache.json` | Stores the RT audience scores between runs. MDBList's free tier allows 1,000 requests a day, so the scores fill in over several runs, starting with the most-voted titles. |

## Setting up RT audience scores

1. Create a free account at <https://mdblist.com> and copy your API key from *Preferences → API*.
2. In this GitHub repo, go to *Settings → Secrets and variables → Actions → New repository secret*. Name it `MDBLIST_API_KEY` and paste the key.
3. Go to *Actions → Update catalogue data → Run workflow*. Later runs happen automatically every day.

## Running locally

```bash
python3 scripts/fetch_data.py               # optionally: MDBLIST_API_KEY=... python3 scripts/fetch_data.py
python3 -m http.server -d docs 8000         # open http://localhost:8000
```
