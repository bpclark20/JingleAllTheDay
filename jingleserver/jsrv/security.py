"""Opaque token helpers (stdlib-only): session ids, sign-in state, and device tokens."""

from __future__ import annotations

import hashlib
import secrets


def generate_token() -> str:
    """A high-entropy opaque secret, e.g. for device tokens or session ids."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Tokens are already high-entropy random, so a plain fast hash is fine for lookup."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
