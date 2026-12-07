"""Small HTTP layer: timeouts, retries, a private disk cache, key redaction.

Standard library only. API keys never appear in error messages, and cache
file names are hashes, so a key that is part of a URL is never written to
disk in plain text.
"""

import hashlib
import json
import os
import socket
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__

# A plain, honest client name. Some hosts (FRED) drop requests whose
# User-Agent pretends to be a browser ("Mozilla/5.0 ..."), and Yahoo rejects
# Python's default one, so neither is used.
DEFAULT_UA = "finance-desk/%s" % __version__
SECRET_PARAMS = {"apikey", "api_key", "token", "key", "secret"}

# Hosts the keyless features need, and the optional keyed ones. Listed in the
# error a sandbox allowlist produces, so the user knows exactly what to allow.
REQUIRED_HOSTS = ("query1.finance.yahoo.com", "feeds.finance.yahoo.com", "www.sec.gov",
                  "data.sec.gov", "fred.stlouisfed.org")
OPTIONAL_HOSTS = ("financialmodelingprep.com", "data.alpaca.markets")

_BLOCK_MARKERS = ("allowlist", "allow list", "not allowed", "egress", "blocked by", "host_not_allowed")


class DataError(Exception):
    """Raised when data cannot be fetched or parsed. Never swallowed silently."""


class NetworkBlocked(DataError):
    """The host could not be reached at all: no network, DNS failure or a sandbox allowlist."""


def blocked_message(host, detail):
    return ("NETWORK BLOCKED: cannot reach %s from this environment (%s). If this runs in Claude's chat "
            "sandbox, its network allowlist is blocking the host. Allow these domains in the chat's "
            "code-execution network settings: %s (optional, only with your own API keys: %s)."
            % (host, detail, ", ".join(REQUIRED_HOSTS), ", ".join(OPTIONAL_HOSTS)))


def cache_dir():
    base = os.environ.get("FINDESK_CACHE")
    if not base:
        root = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
        base = os.path.join(root, "finance-desk")
    return base


def caching_enabled():
    return os.environ.get("FINDESK_NO_CACHE") != "1"


def redact(url):
    """Return the URL with secret query parameters masked."""
    parts = urllib.parse.urlsplit(url)
    query = [
        (k, "***" if k.lower() in SECRET_PARAMS else v)
        for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), ""))


def _cache_path(url):
    return os.path.join(cache_dir(), hashlib.sha256(url.encode("utf-8")).hexdigest())


def _cache_read(url, ttl):
    if not ttl or not caching_enabled():
        return None
    path = _cache_path(url)
    try:
        if time.time() - os.stat(path).st_mtime < ttl:
            with open(path, "rb") as fh:
                return fh.read()
    except OSError:
        pass
    return None


def _cache_write(url, data):
    if not caching_enabled():
        return
    d = cache_dir()
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=d)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, _cache_path(url))
    except OSError:
        pass  # a cache failure must never break a lookup


def _is_proxy_block(exc):
    """An HTTP 403/407 that an egress proxy produced, not the origin server."""
    if exc.code not in (403, 407):
        return False
    if exc.code == 407:
        return True
    headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
    if any(k in headers for k in ("x-deny-reason", "x-proxy-error", "proxy-status")):
        return True
    try:
        body = exc.read(2048).decode("utf-8", "replace").lower()
    except Exception:  # noqa: BLE001 - the body is only a hint
        body = ""
    return any(m in body for m in _BLOCK_MARKERS)


def _is_unreachable(reason):
    """URLError reasons that mean the host can't be reached at all from here."""
    text = str(reason)
    if "Tunnel connection failed" in text:
        return True
    if isinstance(reason, socket.gaierror):
        return True
    return any(m in text for m in ("Name or service not known", "Temporary failure in name resolution",
                                   "nodename nor servname", "Network is unreachable", "No address associated"))


def fetch(url, headers=None, ttl=0, timeout=20, retries=2):
    """GET a URL and return bytes. Raises DataError (NetworkBlocked when unreachable)."""
    cached = _cache_read(url, ttl)
    if cached is not None:
        return cached
    # No default Accept header: FRED stalls requests that send "Accept: */*" with a non-browser client name.
    hdrs = {"User-Agent": DEFAULT_UA}
    if headers:
        hdrs.update(headers)
    host = urllib.parse.urlsplit(url).hostname or url
    last_error, blocked = "unknown error", None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
            if ttl:
                _cache_write(url, data)
            return data
        except urllib.error.HTTPError as exc:
            if _is_proxy_block(exc):
                blocked = "HTTP %s from the network proxy" % exc.code
                break
            last_error = "HTTP %s from %s" % (exc.code, redact(url))
            if exc.code in (400, 401, 403, 404, 422):
                break  # retrying will not help
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if _is_unreachable(reason):
                blocked = str(reason)
                if "Tunnel connection failed: 40" in str(reason):
                    break  # an allowlist answer is deterministic
            else:
                blocked = None
                last_error = "network error for %s: %s" % (redact(url), reason)
        except (TimeoutError, socket.timeout, OSError) as exc:
            blocked = None
            last_error = "network error for %s: %s" % (redact(url), exc)
        if attempt < retries:
            time.sleep(0.75 * (attempt + 1))
    if blocked:
        raise NetworkBlocked(blocked_message(host, blocked))
    raise DataError(last_error)


def fetch_json(url, headers=None, ttl=0, timeout=20):
    raw = fetch(url, headers=headers, ttl=ttl, timeout=timeout)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DataError("invalid JSON from %s: %s" % (redact(url), exc))
