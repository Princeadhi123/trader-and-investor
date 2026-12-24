"""Which servers the program believes when it goes on the internet."""
import os
import ssl
from functools import cache

import certifi
import httpx


@cache
def trusted() -> ssl.SSLContext:
    """Every certificate authority that browsers trust, except emSign. Keys below one of its roots were stolen in October
    2026: with them somebody in the same Wi-Fi can pose as Snowflake or Yahoo, and older versions of certifi still believe
    it (advisory GHSA-6q48-6c7w-9gw2)."""
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):         # somebody chose a list of their own
        return httpx.create_ssl_context()
    good = [block for block in certifi.contents().split("\n\n") if "emSign" not in block]
    return ssl.create_default_context(cadata="\n\n".join(good))
