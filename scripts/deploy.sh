#!/usr/bin/env bash
# Deploys YantraMitra to Cloud Run with hard usage limits.
# Usage (Cloud Shell): PROJECT_ID=yantramitra-516713 ./scripts/deploy.sh
set -euo pipefail
: "${PROJECT_ID:?set PROJECT_ID}"
REGION="${REGION:-asia-south1}"
SERVICE=yantramitra
SA="yantramitra-run@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT_ID"
gcloud services enable run.googleapis.com aiplatform.googleapis.com firestore.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com texttospeech.googleapis.com discoveryengine.googleapis.com

# Firestore (Native mode) keeps work orders, spares and permits across restarts. Free tier covers the demo.
gcloud firestore databases describe --database="(default)" >/dev/null 2>&1 || \
  gcloud firestore databases create --location="$REGION" --type=firestore-native

gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 || \
  gcloud iam service-accounts create yantramitra-run --display-name "YantraMitra Cloud Run"
bind() {  # new service accounts take a few seconds to become visible to IAM
  for i in 1 2 3 4 5 6 7 8; do
    gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:${SA}" --role "$1" --condition=None >/dev/null 2>&1 && return 0
    sleep 10
  done
  echo "failed to grant $1 to ${SA}"; return 1
}
bind roles/aiplatform.user
bind roles/datastore.user
bind roles/discoveryengine.viewer   # query the Vertex AI Search app (scripts/setup_search.py)

# Value of an env var on the running service, so redeploys keep secrets people already use.
current() {
  gcloud run services describe "$SERVICE" --region "$REGION" --format=json 2>/dev/null | python3 -c "
import json, sys
env = json.load(sys.stdin)['spec']['template']['spec']['containers'][0].get('env', [])
print(next((e.get('value', '') for e in env if e['name'] == '$1'), ''))" 2>/dev/null || true
}

CMMS_KEY="${CMMS_API_KEY:-$(head -c 18 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9' | head -c 24)}"
# Permit approval on /board: a PIN for the shift office (and demo judges), and/or Google accounts.
SUP_PIN="${SUPERVISOR_PIN:-$(current SUPERVISOR_PIN)}"
[ -n "$SUP_PIN" ] || SUP_PIN=$(python3 -c 'import secrets; print(secrets.randbelow(900000) + 100000)')
SUP_EMAILS="${SUPERVISOR_EMAILS:-$(current SUPERVISOR_EMAILS)}"

gcloud run deploy "$SERVICE" --source . --region "$REGION" --service-account "$SA" \
  --allow-unauthenticated \
  --min-instances 0 --max-instances 1 --concurrency 20 --cpu 1 --memory 512Mi \
  --timeout 3600 --session-affinity --no-cpu-boost \
  --set-env-vars "^|^GOOGLE_CLOUD_PROJECT=${PROJECT_ID}|STORE=firestore|CMMS_API_KEY=${CMMS_KEY}|LIVE_MODEL=${LIVE_MODEL:-gemini-3.8-live}|LIVE_LOCATION=${LIVE_LOCATION:-us}|TEXT_MODEL=${TEXT_MODEL:-gemini-3.8-flash}|TEXT_LOCATION=${TEXT_LOCATION:-global}|SEARCH_ENGINE_ID=${SEARCH_ENGINE_ID-yantramitra-plant-search}|RECENT_DAYS=${RECENT_DAYS:-30}|SUPERVISOR_PIN=${SUP_PIN}|SUPERVISOR_EMAILS=${SUP_EMAILS}|MAX_SESSION_SECONDS=300|MAX_CONCURRENT_SESSIONS=3|DAILY_VOICE_MINUTES=120|GOOGLE_CLIENT_ID=${GOOGLE_CLIENT_ID:-8567287533-8fc2siqoadnpe84s7lv3ej2ghg4u7enf.apps.googleusercontent.com}|MEMORY_HOURS=${MEMORY_HOURS:-12}|ALLOWED_DOMAIN=${ALLOWED_DOMAIN:-}|LIVE_ASR_HINTS=${LIVE_ASR_HINTS:-1}" \
  --quiet

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')
echo "Deployed: ${URL}"
echo "Supervisor board: ${URL}/board   API docs: ${URL}/docs"
echo "Supervisor PIN for permit approval: ${SUP_PIN}   (kept on redeploy; set SUPERVISOR_PIN to change it)"
echo "Pause the demo any time:  gcloud run services update ${SERVICE} --region ${REGION} --update-env-vars SERVICE_ENABLED=0"
