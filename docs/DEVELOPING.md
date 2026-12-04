# Making changes and deploying

Everything you need to change YantraMitra, test it and put it live.

## What is where

| Thing | Value |
|---|---|
| GitHub repo | https://github.com/Lozsku/yantramitra (branch `main`) |
| Google Cloud project | `yantramitra-516713` |
| Billing account | `01B1D5-CD8816-5E669B` (My Billing Account, with the hackathon credit) |
| Region | `asia-south1` (Mumbai) for Cloud Run, Firestore and the cost guard |
| Cloud Run service | `yantramitra` |
| Live app | https://yantramitra-8567287533.asia-south1.run.app (same service: https://yantramitra-6dxy4tsjoq-el.a.run.app) |
| Supervisor board / API docs / privacy | `/board`, `/docs`, `/privacy` on the same URL |
| Service account the app runs as | `yantramitra-run@yantramitra-516713.iam.gserviceaccount.com` (Vertex AI user, Datastore user) |
| Database | Firestore Native, `(default)` database, `asia-south1` |
| Gemini models | `gemini-3.8-live` (Vertex AI, `us`), `gemini-3.8-flash` (`us-central1`), `gemini-embedding-001` |
| Google sign-in client | `8567287533-8fc2siqoadnpe84s7lv3ej2ghg4u7enf.apps.googleusercontent.com` (Google Auth Platform → Clients → "YantraMitra web") |
| Cost guard | budget `yantramitra-cap` (INR 5,000, gross cost), Pub/Sub topic `budget-alerts`, function `stop-billing` |

## The quickest way: Cloud Shell

Cloud Shell already has `gcloud`, Python, git, and a clone of the repo at `~/yantramitra` that is signed in to GitHub as Lozsku.

1. Open https://shell.cloud.google.com/?project=yantramitra-516713. If it asks to **Authorize**, click it (that lets `gcloud` use your account).
2. Go to the code and get the latest:
   ```bash
   cd ~/yantramitra
   git pull
   ```
3. Edit files. Either use the **Open Editor** button in Cloud Shell, or `nano app/prompts.py`, for example.
4. Run the offline tests (no Google calls, about 2 seconds):
   ```bash
   pip install --user -r requirements.txt pytest   # first time only
   python3 -m pytest -q tests
   ```
5. Deploy:
   ```bash
   PROJECT_ID=yantramitra-516713 bash scripts/deploy.sh
   ```
   This builds the container from the source with Cloud Build and replaces the running service. It takes 3 to 5 minutes. At the end it prints the URL.
6. Check it is up:
   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' https://yantramitra-8567287533.asia-south1.run.app/   # expect 200
   ```
7. Save the change to GitHub:
   ```bash
   git add -A
   git commit -m "Describe the change"
   git push
   ```

If Cloud Shell says the connection was lost, click **Reconnect** (and **Authorize** if asked). Your files in `~` are kept.

## Working on your own laptop instead

```bash
git clone https://github.com/Lozsku/yantramitra.git
cd yantramitra
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt pytest
python -m pytest -q tests
```

To run the app locally against real Gemini, install the Google Cloud CLI, then:

```bash
gcloud auth login
gcloud auth application-default login
gcloud config set project yantramitra-516713
export GOOGLE_CLOUD_PROJECT=yantramitra-516713
uvicorn app.main:app --port 8080 --reload
# open http://localhost:8080
```

Locally the app stores data in SQLite (`/tmp/yantramitra.db`) instead of Firestore, so you can't break live data. Google sign-in won't work on localhost unless you add `http://localhost:8080` as an authorized JavaScript origin on the sign-in client.

To deploy from your laptop, run the same `PROJECT_ID=yantramitra-516713 bash scripts/deploy.sh` from the repo folder.

## Which file to change

| You want to change | File |
|---|---|
| How the agent talks (language, length, safety rules) | `app/prompts.py` (`SYSTEM_PROMPT`) |
| Words the speech recogniser should listen for | `app/prompts.py` (`VOCABULARY`, `vocabulary_note`) |
| Voice, end-of-speech wait, push-to-talk, Gemini settings | `app/live.py` (`build_config`) |
| What the agent can do (tools) | `app/tools.py` |
| Machines, aliases, readings | `data/assets.json`, `app/plant.py` |
| Manuals, SOPs, shift logs | `data/knowledge.json` |
| Past work orders | `data/history.json` |
| Maintenance API (work orders, spares, permits) | `app/cmms.py` |
| Memory length, sign-in, limits | `app/config.py` (or environment variables, below) |
| Technician page | `static/index.html`, `static/app.js`, `static/style.css` |
| Supervisor board | `static/board.html` |
| Diagrams in the docs | `scripts/diagrams/` (see its README) |

## Settings (environment variables)

`scripts/deploy.sh` sets these on every deploy and replaces anything set by hand in the console. So either pass a value in front of the deploy command (the variables marked "yes" below), or edit the number inside `deploy.sh` (marked "edit").

| Variable | Default | What it does | Pass to deploy |
|---|---|---|---|
| `LIVE_MODEL` | `gemini-3.8-live` | Voice model | yes |
| `TEXT_MODEL` | `gemini-3.8-flash` | Typed-chat model (`/api/chat`) | yes |
| `MAX_SESSION_SECONDS` | `300` | Length of one voice session | edit |
| `MAX_CONCURRENT_SESSIONS` | `3` | People talking at once | edit |
| `DAILY_VOICE_MINUTES` | `120` | Voice minutes per day for the whole service | edit |
| `GOOGLE_CLIENT_ID` | the client above | Turns on Google sign-in (to turn it off, delete it from `deploy.sh`) | yes |
| `MEMORY_HOURS` | `12` | How long conversation memory is kept | yes |
| `ALLOWED_DOMAIN` | empty | Only allow sign-in from one Google Workspace domain | yes |
| `LIVE_ASR_HINTS` | `1` | Language and vocabulary hints for speech recognition | yes |
| `SERVICE_ENABLED` | `1` | `0` pauses the demo | no: use the pause command below; a deploy turns the demo back on |

Example: deploy with memory kept for a full day:

```bash
MEMORY_HOURS=24 PROJECT_ID=yantramitra-516713 bash scripts/deploy.sh
```

Change a single setting without rebuilding (lasts until the next deploy):

```bash
gcloud run services update yantramitra --region asia-south1 --update-env-vars MEMORY_HOURS=24
```

## Pause, resume, roll back

```bash
# pause the demo (page loads, voice says it is paused)
gcloud run services update yantramitra --region asia-south1 --update-env-vars SERVICE_ENABLED=0
# resume
gcloud run services update yantramitra --region asia-south1 --update-env-vars SERVICE_ENABLED=1

# a deploy broke something: list revisions and send traffic back to the last good one
gcloud run revisions list --service yantramitra --region asia-south1
gcloud run services update-traffic yantramitra --region asia-south1 --to-revisions REVISION_NAME=100
```

## When something goes wrong

```bash
# recent errors from the app
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="yantramitra" AND severity>=ERROR' \
  --limit 20 --freshness 30m --format='value(textPayload)'
```

* **Page shows "Internal Server Error" after a deploy:** read the errors above. The last time this happened, a new FastAPI release broke the container; versions are now pinned in `requirements.txt`. Upgrade them one at a time and run the tests.
* **Build fails:** the log link printed by `deploy.sh` opens Cloud Build with the full output.
* **Voice says "Too many people" or "minutes used up":** the usage limits in the settings table were reached.
* **Everything stopped and billing shows "disabled":** the cost guard hit the INR 5,000 budget and unlinked billing. Re-link it in Billing → Account management only after checking what used the money.

## Re-run the voice evaluation

From Cloud Shell, after a change to the prompt, tools or speech settings:

```bash
cd ~/yantramitra
python3 eval/make_audio.py                     # first time only: makes the test audio
CMMS_BASE_URL=https://yantramitra-8567287533.asia-south1.run.app/api/cmms \
GOOGLE_CLOUD_PROJECT=yantramitra-516713 python3 -m eval.run_eval
cat eval/out/report.md
ONLY=te_history,hi_pump python3 -m eval.run_eval  # just some clips
```

It takes about 15 minutes for all 27 runs and costs a few rupees.

## After the hackathon

* Sign GitHub out of Cloud Shell: `gh auth logout` (the token is stored in Cloud Shell in plain text).
* To stop all spend, either pause the service as above or delete the project: `gcloud projects delete yantramitra-516713`.
