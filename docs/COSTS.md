# Keeping the demo inside the credit

The prototype runs on a USD 100 promotional credit. These layers make sure nothing is billed beyond it.

| Layer | What it does |
|---|---|
| Separate project | Everything lives in one project, so a budget and a cut-off can target it alone. |
| Budget on gross cost | `yantramitra-cap`, about USD 60 (INR 5,000), counts cost **before** credits, so it fires while credit is still left. Alerts at 50%, 90%, 100%. |
| Automatic billing cut-off | At 100% the budget message triggers `cost_guard/`, which unlinks billing from this project. Every paid service stops. Budget data can lag by a few hours, which is why the cap sits about USD 40 below the credit. |
| Scale to zero, one instance max | Cloud Run `min-instances 0`, `max-instances 1`, no CPU boost. No traffic means no compute cost. |
| Session limits | 5 minutes per conversation, 3 at a time, 12 per IP per hour, 120 voice minutes per day for the whole service. |
| Pause switch | `gcloud run services update yantramitra --region asia-south1 --update-env-vars SERVICE_ENABLED=0` |
| Free-tier storage | Firestore usage for the demo stays within the free tier. |
| Vertex AI Search | Pay per query (Standard USD 1.50, Enterprise USD 4 per 1,000; a free monthly allowance of 10,000 queries applies to new accounts). The index of 19 small documents is a few MB, inside the 10 GiB free storage. Each voice question costs at most one search. |
| Hedged calls | When a Gemini call is slow, one duplicate is sent (typed chat after 6 s, the yes check after 1.5 s). This adds a few extra short calls a day. |

The ADK engineer agent is **not** deployed to Agent Engine, which bills for running vCPU and memory. Check its pricing before deploying, and delete it after the demo (`python engineer_agent/deploy.py --delete <resource name>`).

After judging, delete the project (`gcloud projects delete <id>`) to stop everything.
