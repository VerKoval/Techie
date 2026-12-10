"""Models, limits and the list of websites the web agent may trust."""

import os

from agents import ModelSettings, set_tracing_disabled
from agents.extensions.models.litellm_model import LitellmModel

set_tracing_disabled(True)

# Gemini on Vertex through LiteLLM. On Cloud Run the service account authenticates; no API key.
# Which project pays for Gemini: an env var wins, otherwise the class project. Without this,
# LiteLLM falls back to gcloud's default project, which may not have Vertex AI turned on.
os.environ.setdefault("VERTEXAI_PROJECT", os.environ.get("GOOGLE_CLOUD_PROJECT", "techie-517303"))

MODEL_NAME = os.environ.get("TECHIE_MODEL", "vertex_ai/gemini-3.5-flash")
FAST_MODEL_NAME = os.environ.get("TECHIE_FAST_MODEL", "vertex_ai/gemini-3.5-flash-lite")
VERTEX_LOCATION = os.environ.get("VERTEX_LOCATION", "global")

EMBED_MODEL = os.environ.get("TECHIE_EMBED_MODEL", "vertex_ai/text-embedding-005")
EMBED_LOCATION = os.environ.get("TECHIE_EMBED_LOCATION", "us-central1")

MODEL = LitellmModel(model=MODEL_NAME, api_key="unused")
FAST_MODEL = LitellmModel(model=FAST_MODEL_NAME, api_key="unused")
# Long plans can take a while to write: allow 180 s per call, and retry twice (6 retries x 90 s
# could keep her waiting far past the grader's 5 minutes).
SETTINGS = ModelSettings(extra_args={"vertex_location": VERTEX_LOCATION, "timeout": 180, "num_retries": 2})

# Where memory, manuals, guides and sessions live. Cloud Run's disk is wiped on restart, so set
# TECHIE_BUCKET there to keep them in Cloud Storage. Locally they go in ./data.
BUCKET = os.environ.get("TECHIE_BUCKET", "")
DATA_DIR = os.environ.get("TECHIE_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))

# Guardrail limits.
MAX_TROUBLESHOOT_STEPS = 6  # "something is broken": after this many failed steps, call family
MAX_TRIES_PER_STEP = 2  # "how do I": if she is stuck on one step this many times, call family
MAX_DEPTH = 3  # how many times one step can be broken down smaller before Techie calls family
MAX_DETOURS = 3  # times she can get lost in one conversation before Techie calls family
MAX_REWRITES = 2  # simplifier/critic rounds before the safest fallback wording is used
MAX_WORDS = 30

# The web agent only trusts official manufacturer and app support sites.
ALLOWED_DOMAINS = [
    d.strip() for d in os.environ.get("TECHIE_ALLOWED_DOMAINS", "").split(",") if d.strip()
] or [
    "apple.com", "samsung.com", "whatsapp.com", "google.com", "android.com", "lg.com", "sony.com",
    "roku.com", "amazon.com", "microsoft.com", "vizio.com", "tcl.com", "hisense-usa.com", "motorola.com",
    "panasonic.com", "philips.com", "xfinity.com", "spectrum.net", "verizon.com", "att.com", "t-mobile.com",
    "facebook.com", "zoom.us", "netflix.com",
]
