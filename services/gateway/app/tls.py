"""One TLS certificate store for the gateway's own HTTP calls.

httpx reads the whole certificate bundle every time a client is made, even for plain http: URLs.
That took 750 ms of an 890 ms message job when load tested on the development laptop, because an
AI client is made per job. The store never changes while the process runs, so it is read once.
"""

import ssl
from functools import lru_cache

import certifi


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    """The same certificates httpx uses by default when it ignores the environment."""
    return ssl.create_default_context(cafile=certifi.where())
