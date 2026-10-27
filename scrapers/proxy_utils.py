"""Shared Playwright proxy helper.

Apify exposes a ready-to-use proxy URL via APP_PROXY_URL. Browser scrapers
(Instagram, Facebook, Google Maps) should use it because the platform's
datacenter IPs are frequently blocked by those sites. Setting HTTP_PROXY
globally is NOT an option - it would also route the Apify API client through
the proxy and break it.
"""

import os
from typing import Optional
from urllib.parse import unquote, urlparse


def playwright_proxy(env_var: Optional[str] = None) -> Optional[dict]:
    """Return a Playwright proxy dict from an env var, or None.

    Accepts URLs such as ``http://user:pass@proxy.apify.com:8000`` or
    ``proxy.apify.com:8000``. Credentials are URL-decoded.
    """
    raw = ""
    if env_var:
        raw = os.environ.get(env_var, "")
    raw = (raw or os.environ.get("APP_PROXY_URL", "")).strip()
    if not raw:
        return None

    try:
        parsed = urlparse(raw if "://" in raw else f"http://{raw}")
        if not parsed.hostname:
            return None
        server = f"{parsed.scheme or 'http'}://{parsed.hostname}"
        if parsed.port:
            server += f":{parsed.port}"
        proxy = {"server": server}
        if parsed.username:
            proxy["username"] = unquote(parsed.username)
        if parsed.password:
            proxy["password"] = unquote(parsed.password)
        return proxy
    except Exception:
        return None
