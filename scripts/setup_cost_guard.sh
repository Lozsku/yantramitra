#!/usr/bin/env bash
# Run once, BEFORE deploying the app. Creates:
#  1. a Pub/Sub topic for budget updates,
#  2. a budget on this project only, counted on gross cost (credits ignored), alerts at 50/90/100%,
#  3. a function that unlinks billing from the project when the budget is reached.
# Usage: PROJECT_ID=yantramitra-516713 BILLING_ACCOUNT=01B1D5-CD8816-5E669B BUDGET=5000INR ./scripts/setup_cost_guard.sh
set -euo pipefail
: "${PROJECT_ID:?set PROJECT_ID}"
: "${BILLING_ACCOUNT:?set BILLING_ACCOUNT}"
BUDGET="${BUDGET:-5000INR}"          # about USD 60, well under the USD 100 credit
REGION="${REGION:-asia-south1}"
TOPIC=budget-alerts
SA="billing-guard@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT_ID"
gcloud services enable pubsub.googleapis.com cloudfunctions.googleapis.com run.googleapis.com \
  cloudbuild.googleapis.com eventarc.googleapis.com cloudbilling.googleapis.com billingbudgets.googleapis.com \
  artifactregistry.googleapis.com

gcloud pubsub topics describe "$TOPIC" >/dev/null 2>&1 || gcloud pubsub topics create "$TOPIC"

gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 || \
  gcloud iam service-accounts create billing-guard --display-name "Unlinks billing when budget is hit"
# Project Billing Manager on this project only: enough to unlink billing, nothing else.
bind() {  # new service accounts take a few seconds to become visible to IAM
  for i in 1 2 3 4 5 6 7 8; do
    gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:${SA}" --role "$1" --condition=None >/dev/null 2>&1 && return 0
    sleep 10
  done
  echo "failed to grant $1 to ${SA}"; return 1
}
bind roles/billing.projectManager

gcloud functions deploy stop-billing --gen2 --runtime python312 --region "$REGION" \
  --source cost_guard --entry-point stop_billing --trigger-topic "$TOPIC" \
  --service-account "$SA" --set-env-vars "TARGET_PROJECT=${PROJECT_ID}" \
  --max-instances 1 --memory 256Mi --quiet

if ! gcloud billing budgets list --billing-account "$BILLING_ACCOUNT" --format="value(displayName)" | grep -q "yantramitra-cap"; then
  gcloud billing budgets create --billing-account "$BILLING_ACCOUNT" \
    --display-name "yantramitra-cap" --budget-amount "$BUDGET" \
    --filter-projects "projects/${PROJECT_ID}" \
    --credit-types-treatment exclude-all-credits \
    --threshold-rule percent=0.5 --threshold-rule percent=0.9 --threshold-rule percent=1.0 \
    --notifications-rule-pubsub-topic "projects/${PROJECT_ID}/topics/${TOPIC}"
fi
echo "Cost guard ready: budget ${BUDGET} on ${PROJECT_ID}, billing is unlinked automatically at 100%."
