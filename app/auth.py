"""Optional Google sign-in.

The browser signs in with Google Identity Services and sends the Google ID token over the
WebSocket. The server verifies the token's signature, audience and expiry with Google's
public keys, then uses the account id as the memory key and the name on work orders.
Without GOOGLE_CLIENT_ID, sign-in is hidden and the app works anonymously (device memory).
ALLOWED_DOMAIN restricts sign-in to one Google Workspace domain, as a plant would.
"""
import logging
from typing import Optional

from . import config

log = logging.getLogger("auth")


def enabled() -> bool:
    return bool(config.GOOGLE_CLIENT_ID)


def verify(id_token: str) -> Optional[dict]:
    if not (enabled() and id_token):
        return None
    try:
        from google.auth.transport import requests as greq
        from google.oauth2 import id_token as gid
        info = gid.verify_oauth2_token(id_token, greq.Request(), config.GOOGLE_CLIENT_ID)
    except Exception as e:
        log.warning("id token rejected: %s", e)
        return None
    if info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return None
    if config.ALLOWED_DOMAIN and info.get("hd") != config.ALLOWED_DOMAIN:
        log.warning("sign-in from outside %s refused", config.ALLOWED_DOMAIN)
        return None
    return {"uid": "g:" + info["sub"], "name": info.get("name") or info.get("email", "").split("@")[0],
            "email": info.get("email"), "email_verified": bool(info.get("email_verified")), "picture": info.get("picture")}
