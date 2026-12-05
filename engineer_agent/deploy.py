"""Deploy the engineer agent to Vertex AI Agent Engine, ready to register in Gemini Enterprise.

    PROJECT_ID=<project> python engineer_agent/deploy.py

Agent Engine bills for the vCPU and memory of the running agent; check current pricing before
leaving it deployed, and delete it with `python engineer_agent/deploy.py --delete <resource name>`.
"""
import os
import sys

import vertexai
from vertexai import agent_engines

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from yantramitra_engineer.agent import root_agent  # noqa: E402

PROJECT = os.environ.get("PROJECT_ID") or sys.exit("set PROJECT_ID")
REGION = os.environ.get("AGENT_REGION", "us-central1")
STAGING = os.environ.get("STAGING_BUCKET", f"gs://{PROJECT}-plant-docs")

vertexai.init(project=PROJECT, location=REGION, staging_bucket=STAGING)
if len(sys.argv) == 3 and sys.argv[1] == "--delete":
    agent_engines.get(sys.argv[2]).delete(force=True)
    print("deleted", sys.argv[2])
    sys.exit()
remote = agent_engines.create(
    agent_engines.AdkApp(agent=root_agent),
    display_name="YantraMitra engineer agent",
    requirements=open(os.path.join(os.path.dirname(__file__), "requirements.txt")).read().split(),
    extra_packages=[os.path.join(os.path.dirname(os.path.abspath(__file__)), "yantramitra_engineer")],
    env_vars={"SEARCH_ENGINE_ID": os.environ.get("SEARCH_ENGINE_ID", "yantramitra-plant-search"),
              "GOOGLE_CLOUD_LOCATION": "global"},
)
print("Deployed:", remote.resource_name)
print("Register it in Gemini Enterprise: Agents > Add agent > Custom agent via Agent Engine, with this resource name.")
