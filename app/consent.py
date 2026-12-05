"""Did the technician say yes to the read-back?

The confirm gate used to check only that the technician spoke after the read-back, so
"no, make it P1" followed by a hasty confirm_action would still have created the record.
Now the gate reads what was actually heard:

  1. Common yes / no words in Telugu, Hindi, Tamil, Marathi and English (both scripts) decide
     clear answers instantly, with no model call.
  2. Anything else ("problem ledu, chey", "yes but make it P1", a garbled transcript) goes to
     Gemini Flash with the read-back for a one-word YES / NO / UNCLEAR judgement.
  3. Only YES lets the action through. If the classifier cannot be reached, the answer is UNCLEAR
     and the agent asks again: a missed yes costs one question, a missed no costs a wrong record.
"""
import asyncio
import logging
import re

from . import config
from .hedge import hedged

log = logging.getLogger("consent")

YES = {
    # English
    "yes", "yeah", "yep", "yup", "ok", "okay", "sure", "confirm", "confirmed", "go ahead", "do it", "proceed", "correct",
    # Hindi / Hinglish
    "haan", "haa", "han", "ha", "ji", "ji haan", "theek hai", "thik hai", "theek", "kar do", "karo", "bana do", "bhej do",
    "हाँ", "हां", "हा", "जी", "जी हाँ", "ठीक है", "ठीक", "कर दो", "करो", "बना दो", "भेज दो",
    # Telugu
    "avunu", "avnu", "sare", "saree", "cheyyi", "chey", "cheyandi", "chesey", "pampu", "pampinchu",
    "అవును", "సరే", "చెయ్యి", "చేయి", "చేయండి", "చేసేయ్", "పంపు", "పంపించు", "ఓకే",
    # Tamil
    "aama", "aamaa", "aamam", "sari", "seri", "pannunga", "pannu",
    "ஆமா", "ஆமாம்", "சரி", "பண்ணுங்க", "பண்ணு",
    # Marathi
    "ho", "hoy", "chalel", "kara",
    "हो", "होय", "चालेल", "करा",
}
NO = {
    # English
    "no", "nope", "not", "don't", "dont", "do not", "stop", "wait", "cancel", "change", "hold on", "later", "wrong",
    # Hindi / Hinglish
    "nahi", "nahin", "nai", "mat", "mat karo", "ruko", "ruk", "rukiye", "badlo", "galat",
    "नहीं", "नही", "मत", "रुको", "रुकिए", "बदलो", "गलत",
    # Telugu
    "vaddu", "ledu", "kaadu", "kadu", "aagu", "aagandi", "maarchu",
    "వద్దు", "లేదు", "కాదు", "ఆగు", "ఆగండి", "మార్చు",
    # Tamil
    "venda", "vendam", "vendaam", "illa", "illai", "niruthu",
    "வேண்டாம்", "இல்லை", "இல்ல", "நிறுத்து",
    # Marathi
    "nako", "naka", "nahi", "thamba",
    "नको", "नाही", "थांबा",
}
# "Yes, but..." is a change, not a yes: these send the reply to the model even when a yes word is present.
BUT = {"but", "except", "instead", "only", "lekin", "magar", "par", "kaani", "kani", "aanaa", "aana", "pan", "p1", "p2", "p3",
       "लेकिन", "मगर", "पर", "కానీ", "ஆனா", "ஆனால்", "पण"}
_SPLIT = re.compile(r"[\s,.!?;:।॥\"'()\[\]-]+")


def _words(text: str) -> str:
    # Indic vowel signs are not "word" characters to a regex, so split on spaces and punctuation only.
    return " " + " ".join(t for t in _SPLIT.split(text.lower().replace("’", "'")) if t) + " "


def _has(words: str, vocab: set) -> bool:
    return any(f" {w} " in words for w in vocab)


def quick(text: str) -> str:
    """'yes', 'no', 'unclear' (needs a closer look) or 'none' (nothing was heard)."""
    if not text or not text.strip():
        return "none"
    w = _words(text)
    # "don't" splits into "don t" after punctuation handling; check the raw form as well.
    y, n = _has(w, YES), _has(w, NO) or " don t " in w
    if y and not n and not _has(w, BUT):
        return "yes"
    if n and not y:
        return "no"
    return "unclear"


PROMPT = """A maintenance technician on a noisy plant floor was asked to confirm this action:
"{read_back}"
Their spoken reply (speech-to-text, may be Telugu, Hindi, Tamil, Marathi, English or mixed, possibly garbled):
"{reply}"
Did they agree to go ahead exactly as read back? Answer with one word:
YES if they clearly agreed; NO if they refused, asked to wait, or wanted any change; UNCLEAR otherwise."""


_client = None


async def _ask_model(read_back: str, reply: str) -> str:
    global _client
    from google import genai
    from google.genai import types
    if _client is None:
        _client = genai.Client(vertexai=True, project=config.PROJECT, location=config.TEXT_LOCATION)
    cfg = types.GenerateContentConfig(temperature=0, max_output_tokens=300,
                                      thinking_config=types.ThinkingConfig(thinking_level="LOW"))
    resp = await hedged(lambda: _client.aio.models.generate_content(
        model=config.CONSENT_MODEL, contents=PROMPT.format(read_back=read_back, reply=reply), config=cfg), after=1.5)
    word = (resp.text or "").strip().upper()
    return "yes" if word.startswith("YES") else "no" if word.startswith("NO") else "unclear"


async def judge(read_back: str, reply: str, timeout: float = 4.0) -> str:
    q = quick(reply)
    if q != "unclear" or not config.PROJECT:
        return q
    try:
        return await asyncio.wait_for(_ask_model(read_back, reply), timeout)
    except Exception as e:
        log.warning("consent classifier unavailable (%s); asking again", e)
        return "unclear"
