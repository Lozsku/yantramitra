"""Budget kill switch.

A Cloud Billing budget publishes to Pub/Sub. When reported cost reaches the budget, this
function unlinks billing from the project. Every paid service in the project stops, so
spend cannot run past the cap. Re-link billing in the console to resume.
Pattern from Google's "Disable billing usage with notifications" guide.
"""
import base64
import json
import os

import functions_framework
import google.auth
from google.auth.transport.requests import AuthorizedSession

PROJECT_ID = os.environ["TARGET_PROJECT"]


@functions_framework.cloud_event
def stop_billing(event):
    data = json.loads(base64.b64decode(event.data["message"]["data"]).decode())
    cost, budget = float(data.get("costAmount", 0)), float(data.get("budgetAmount", 0))
    print(f"budget update: cost={cost} budget={budget} {data.get('currencyCode')}")
    if budget <= 0 or cost < budget:
        return
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-billing"])
    s = AuthorizedSession(creds)
    url = f"https://cloudbilling.googleapis.com/v1/projects/{PROJECT_ID}/billingInfo"
    info = s.get(url).json()
    if not info.get("billingEnabled"):
        print("billing already disabled")
        return
    r = s.put(url, json={"billingAccountName": ""})
    print("billing disabled" if r.ok else f"failed to disable billing: {r.status_code} {r.text}")
