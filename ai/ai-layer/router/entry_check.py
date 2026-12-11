"""One tiny real call through a single model and key, with no fallback: how a
key or a chain entry is checked before it is trusted."""
import litellm

from .config import _get_oauth_token

# A stored secret with this value means "read the Claude subscription token
# from the file `claude login` writes", see the router module.
CLAUDE_LOGIN_FILE = "claude-login-file"

# Long enough for a slow free tier to answer a one-word prompt, short enough
# that the Settings screen doesn't hang. Engineering guess.
CHECK_TIMEOUT_SECONDS = 30
# The reply is thrown away; a few tokens keep the check nearly free.
CHECK_MAX_TOKENS = 5


def resolve_secret(secret: str) -> str | None:
    return _get_oauth_token() if secret == CLAUDE_LOGIN_FILE else secret


def try_entry(secret: str, model: str) -> dict:
    """{"ok": True} or {"ok": False, "error": "..."}, the provider's own error
    text with the secret scrubbed out of it."""
    api_key = resolve_secret(secret)
    if not api_key:
        return {"ok": False, "error": "No Claude login token found on this machine."}
    try:
        litellm.completion(
            model=model,
            messages=[{"role": "user", "content": "Reply with OK."}],
            api_key=api_key,
            max_tokens=CHECK_MAX_TOKENS,
            timeout=CHECK_TIMEOUT_SECONDS,
            num_retries=0,
        )
    except Exception as e:  # any provider failure is the answer, not a crash
        return {"ok": False, "error": str(e).replace(api_key, "[key]")}
    return {"ok": True}
