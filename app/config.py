"""Runtime settings, all overridable with environment variables."""
import os

PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
# Gemini Live is served from multi-region endpoints ("us", "eu"); gemini-3.8-flash only from "global"
# (us-central1 returns 404 for it); the embedding model from a region (the SDK gets 404 for it on "global").
LIVE_LOCATION = os.getenv("LIVE_LOCATION", "us")
TEXT_LOCATION = os.getenv("TEXT_LOCATION", "global")
EMBED_LOCATION = os.getenv("EMBED_LOCATION", "us-central1")
LIVE_MODEL = os.getenv("LIVE_MODEL", "gemini-3.8-live")
TEXT_MODEL = os.getenv("TEXT_MODEL", "gemini-3.8-flash")
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")
# Small, fast model for the one-word "did they say yes?" check in the confirm gate (about 1 s).
CONSENT_MODEL = os.getenv("CONSENT_MODEL", "gemini-3.5-flash-lite")
VOICE = os.getenv("VOICE", "Kore")
# Vertex AI Search app over the plant documents (scripts/setup_search.sh). Empty = local index only.
SEARCH_ENGINE_ID = os.getenv("SEARCH_ENGINE_ID", "")
SEARCH_LOCATION = os.getenv("SEARCH_LOCATION", "global")
# Shift chats and tickets this many days old or newer count as recent field reports (ranked up, and one keeps a slot).
RECENT_DAYS = int(os.getenv("RECENT_DAYS", "30"))
# Speech recognition hints: expected languages and plant vocabulary (set LIVE_ASR_HINTS=0 to turn off).
LIVE_ASR_HINTS = os.getenv("LIVE_ASR_HINTS", "1") == "1"
ASR_LANGUAGES = os.getenv("ASR_LANGUAGES", "te-IN,hi-IN,ta-IN,mr-IN,en-IN").split(",")

# Optional Google sign-in (OAuth web client id). Empty = anonymous, memory kept per browser.
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
ALLOWED_DOMAIN = os.getenv("ALLOWED_DOMAIN", "")      # e.g. a plant's Workspace domain
MEMORY_HOURS = float(os.getenv("MEMORY_HOURS", "12"))  # roughly one shift
# Past conversations stay listed (to read or continue) for HISTORY_DAYS, at most MAX_CONVERSATIONS per person.
HISTORY_DAYS = float(os.getenv("HISTORY_DAYS", "30"))
MAX_CONVERSATIONS = int(os.getenv("MAX_CONVERSATIONS", "30"))

# Who may approve permits on /board: Google accounts in SUPERVISOR_EMAILS (comma separated),
# or anyone with SUPERVISOR_PIN (for a shared shift-office screen, or demo judges).
# With neither set, nobody can approve.
SUPERVISOR_EMAILS = {e.strip().lower() for e in os.getenv("SUPERVISOR_EMAILS", "").split(",") if e.strip()}
SUPERVISOR_PIN = os.getenv("SUPERVISOR_PIN", "")

# Where the Action agent sends work orders. Defaults to this service's own maintenance API;
# point it at an SAP PM / Maximo adapter in production.
CMMS_BASE_URL = os.getenv("CMMS_BASE_URL", "http://127.0.0.1:8080/api/cmms")
CMMS_API_KEY = os.getenv("CMMS_API_KEY", "dev-key")

# Storage: "firestore" in Cloud Run, "sqlite" locally.
STORE = os.getenv("STORE", "sqlite")
SQLITE_PATH = os.getenv("SQLITE_PATH", "/tmp/yantramitra.db")

# Cost guards (see docs/COSTS.md)
SERVICE_ENABLED = os.getenv("SERVICE_ENABLED", "1") == "1"
MAX_SESSION_SECONDS = int(os.getenv("MAX_SESSION_SECONDS", "300"))      # 5 min per conversation
LIVE_RECONNECTS = int(os.getenv("LIVE_RECONNECTS", "2"))          # transparent resumes if Gemini drops the socket
MAX_CONCURRENT_SESSIONS = int(os.getenv("MAX_CONCURRENT_SESSIONS", "3"))
DAILY_VOICE_MINUTES = int(os.getenv("DAILY_VOICE_MINUTES", "120"))       # whole service, per UTC day
MAX_SESSIONS_PER_IP_HOUR = int(os.getenv("MAX_SESSIONS_PER_IP_HOUR", "12"))

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
