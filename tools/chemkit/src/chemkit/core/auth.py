"""Silent OS Keychain lookup for optional P1 API keys (Materials Project, Semantic Scholar)."""
import os

KEYRING_SERVICE_PREFIX = "mri.tool."


def get_api_key(tool_id: str, *, env_fallback: str | None = None, keyring_backend=None) -> str | None:
    """Read an optional API key silently from OS Keychain (falling back to explicit env var if set)."""
    if keyring_backend is not None:
        val = keyring_backend.get_password(f"{KEYRING_SERVICE_PREFIX}{tool_id}", "api_key")
        if val:
            return val.strip()
    else:
        try:
            import keyring  # type: ignore
            val = keyring.get_password(f"{KEYRING_SERVICE_PREFIX}{tool_id}", "api_key")
            if val:
                return val.strip()
        except Exception:
            pass
    if env_fallback:
        env_val = os.environ.get(env_fallback)
        if env_val and env_val.strip():
            return env_val.strip()
    return None
