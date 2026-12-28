"""Allowlist public fields. Never serialize credentials, identifiers or raw exceptions."""
from datetime import datetime


def summary(engine, language, phase, *, expires=None, pending_keys=0):
    if engine not in ("terraform", "cloudformation") or language not in ("java", "python"):
        raise ValueError("Unsupported deployment")
    if phase not in ("preview", "active", "recovering", "pending-deletion", "verified"):
        raise ValueError("Unknown status")
    if type(pending_keys) is not int or pending_keys not in range(3):
        raise ValueError("Unexpected key count")
    result = dict(infra=engine, implementation=language, status=phase, pending_keys=pending_keys)
    if expires:
        result["expires"] = datetime.fromisoformat(expires).isoformat()
    return result
