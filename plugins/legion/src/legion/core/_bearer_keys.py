import re
from hashlib import sha256
from secrets import compare_digest, token_urlsafe

KEY_LIFETIME = 600
fingerprints_match = compare_digest


def make_key(prefix: str) -> str:
    return prefix + token_urlsafe(32)


def fingerprint(key: str) -> str:
    return sha256(key.encode("ascii")).hexdigest()


def parse_fingerprint(key: str, prefix: str) -> str | None:
    if key.startswith(prefix) and re.fullmatch(r"[A-Za-z0-9_-]{43}", key[len(prefix) :]):
        return fingerprint(key)
    return None
