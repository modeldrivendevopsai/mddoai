import threading

import litellm
from litellm import Router
from litellm.integrations.custom_logger import CustomLogger
from .config import KEYS_DB_PATH, KEYS_ENCRYPTION_KEY, MODELS, _get_oauth_token
from .entry_check import CLAUDE_LOGIN_FILE
from .key_store import KeyStore
from .logger import log_call, log_deployment_failure
from .usage import UsageLog, error_type_of

# Newer models drop support for request params older ones accepted (confirmed
# for real: litellm itself rejects temperature=0 for claude-sonnet-5 client-side,
# "Only temperature=1 is supported", before ever calling the API) — litellm's own
# per-model capability table already knows which params a given model supports,
# so silently dropping an unsupported one here is more robust than this project
# hardcoding its own list of which models reject which params, a list that goes
# stale the moment Anthropic (or any other provider) changes another model.
litellm.drop_params = True


class _FallbackLogger(CustomLogger):
    """Logs every individual deployment failure litellm's Router hits while
    working through the fallback chain — without this, a request that
    silently falls back through 1-2 failed providers before succeeding is
    indistinguishable in the logs from one that hit its first choice
    cleanly (see log_deployment_failure's own docstring for the real
    incident that surfaced this gap). log_call() (below) still logs the one
    model that ultimately succeeded; this only covers the failed attempts
    along the way."""

    def log_failure_event(self, kwargs, response_obj, start_time, end_time):
        log_deployment_failure(kwargs.get("model", "unknown"), str(kwargs.get("exception", "unknown error")))

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        self.log_failure_event(kwargs, response_obj, start_time, end_time)


litellm.callbacks = [_FallbackLogger()]

# A stored secret of CLAUDE_LOGIN_FILE means "read the Claude subscription
# token fresh from ~/.claude/.credentials.json on every request", the file
# `claude login` writes and the CLI refreshes about hourly. Storing the token
# itself would go stale within the hour.
_OAUTH_TOKEN_PREFIX = "sk-ant-oat"


class NoChainConfigured(RuntimeError):
    """The chain has no enabled entries, so there is nothing to call."""


store = KeyStore(KEYS_DB_PATH, KEYS_ENCRYPTION_KEY)
usage = UsageLog(KEYS_DB_PATH)
usage.prune()


def _entry_and_latency(kwargs, start_time, end_time) -> tuple[str | None, int]:
    # Each deployment's model_info id is its chain entry id (see reload_chain).
    # A call with none, such as a key check, is not a chain call and isn't counted.
    params = kwargs.get("litellm_params") or {}
    entry_id = (params.get("model_info") or {}).get("id")
    try:
        latency_ms = int((end_time - start_time).total_seconds() * 1000)
    except (TypeError, AttributeError):
        latency_ms = 0
    return entry_id, latency_ms


def _record_success(kwargs, response, start_time, end_time):
    entry_id, latency_ms = _entry_and_latency(kwargs, start_time, end_time)
    if entry_id is None:
        return
    tokens = getattr(response, "usage", None)
    usage.record(
        entry_id, kwargs.get("model", ""), ok=True, latency_ms=latency_ms,
        input_tokens=getattr(tokens, "prompt_tokens", 0), output_tokens=getattr(tokens, "completion_tokens", 0),
    )


def _record_failure(kwargs, response, start_time, end_time):
    entry_id, latency_ms = _entry_and_latency(kwargs, start_time, end_time)
    if entry_id is None:
        return
    exception = kwargs.get("exception")
    error = str(exception) if exception is not None else "unknown error"
    api_key = kwargs.get("api_key") or (kwargs.get("litellm_params") or {}).get("api_key")
    if api_key:
        error = error.replace(api_key, "[key]")
    usage.record(entry_id, kwargs.get("model", ""), ok=False, error_type=error_type_of(exception), error=error, latency_ms=latency_ms)


# Plain-function callbacks: LiteLLM calls these for every attempt the Router
# makes, fallbacks included, on its own logging thread.
litellm.success_callback = [_record_success]
litellm.failure_callback = [_record_failure]


def _env_models_for_import() -> list[dict]:
    # A subscription token that came from the credentials file, not from
    # CLAUDE_CODE_OAUTH_TOKEN, is imported as the file marker so it keeps refreshing.
    models = []
    for m in MODELS:
        if m["key"] and m.get("from_login_file"):
            m = {**m, "key": CLAUDE_LOGIN_FILE}
        models.append(m)
    return models


def _litellm_params(m: dict) -> dict:
    # Pass the raw key. LiteLLM's Anthropic provider detects sk-ant-oat* tokens
    # and automatically sets Authorization: Bearer + adds the oauth-2025-04-20 beta
    # header (see litellm/llms/anthropic/common_utils.py:get_anthropic_headers).
    # Wrapping with "Bearer " here would defeat that detection.
    return {"model": m["model"], "api_key": m["key"]}


_lock = threading.Lock()
_router: Router | None = None
# Chain entry ids, top to bottom: the router's model names, and what /chat's `model` may name.
_names: list[str] = []
_provider: dict[str, str] = {}
# Bare model names (litellm strips the provider prefix on exceptions) of entries
# that use a Claude subscription token, for the clearer auth error below.
_oauth_models: set[str] = set()
_uses_login_file = False
_login_file_token: str | None = None


def reload_chain() -> None:
    """Rebuilds the router from the enabled chain entries, in order. Called at
    startup and after every change to keys or the chain; requests already in
    flight finish on the router they started with."""
    global _router, _names, _provider, _oauth_models, _uses_login_file, _login_file_token
    with _lock:
        entries = store.enabled_chain()
        login_token = _get_oauth_token() if any(e["api_key"] == CLAUDE_LOGIN_FILE for e in entries) else None
        deployments, oauth_models = [], set()
        for e in entries:
            key = login_token if e["api_key"] == CLAUDE_LOGIN_FILE else e["api_key"]
            if not key:
                continue  # the login file is missing or unreadable right now
            if key.startswith(_OAUTH_TOKEN_PREFIX):
                oauth_models.add(e["model"].split("/", 1)[-1])
            deployments.append({
                "model_name": e["id"],
                "litellm_params": _litellm_params({"model": e["model"], "key": key}),
                "model_info": {"id": e["id"]},
            })
        names = [d["model_name"] for d in deployments]
        _router = Router(
            model_list=deployments,
            fallbacks=[{names[i]: names[i + 1:]} for i in range(len(names) - 1)],
            num_retries=0,
        ) if deployments else None
        _names = names
        # Keyed by the bare model name too: litellm reports response.model without the provider prefix.
        _provider = {
            name: e["model"].split("/", 1)[0] for e in entries for name in (e["model"], e["model"].split("/", 1)[-1])
        }
        _oauth_models = oauth_models
        _uses_login_file = login_token is not None or any(e["api_key"] == CLAUDE_LOGIN_FILE for e in entries)
        _login_file_token = login_token


def chain_names() -> list[str]:
    """Ids of the chain entries the router can call right now, top to bottom."""
    return list(_names)


def _refresh_login_file_token() -> None:
    """Rebuilds the router if the Claude login file's token changed since the
    last build. A falsy read (file briefly unreadable) keeps the last good token."""
    if not _uses_login_file:
        return
    fresh = _get_oauth_token()
    if fresh and fresh != _login_file_token:
        reload_chain()


store.import_from_env(_env_models_for_import())
reload_chain()


AUTO = "auto"


def _is_temperature_deprecation(exc: Exception) -> bool:
    # Anthropic deprecated `temperature` outright for Claude Sonnet 5 and
    # Opus 4.8 onward: the API 400s the instant the field is present at all,
    # even set to a default value ("`temperature` is deprecated for this
    # model"), confirmed for real against the live API. Rather than hardcode
    # a list of which model names this applies to (which changes every time
    # Anthropic retires the parameter for another model), detect the real
    # error and retry once without it - the same shape as this module's own
    # fallback-on-failure design one level up.
    message = str(exc).lower()
    return "temperature" in message and "deprecated" in message


# Models confirmed, for real, this process lifetime, to reject `temperature`
# outright. `litellm.drop_params` already silently strips it for models
# litellm's own compatibility database knows about; this set instead covers
# a model litellm doesn't (yet) know about, so the first call still pays the
# real failing round trip once, but every later call to that same model in
# this process skips straight to the no-temperature request instead of
# repeating the same doomed call every time.
_confirmed_no_temperature: set[str] = set()


def chat(messages: list[dict], model: str | None = None, **kwargs):
    """Call the LLM. `model="auto"` (or omitted/unrecognized) runs the whole chain
    from the top; naming a chain entry id starts there instead. Either way, litellm
    falls back through the entries below it on failure."""
    _refresh_login_file_token()
    # Both under the lock: reload_chain sets them one after the other, and a
    # router from one build with the names of another could start on an entry it no longer has.
    with _lock:
        router, names = _router, _names
    if router is None or not names:
        raise NoChainConfigured("No LLM keys are in the chain. Add a key in Settings.")
    requested_a_specific_entry = model is not None and model != AUTO and model in names
    if model is not None and model != AUTO and not requested_a_specific_entry:
        print(f"Model '{model}' is not in the chain now; running the whole chain instead.")
    starting_model = model if requested_a_specific_entry else names[0]
    if "temperature" in kwargs and starting_model in _confirmed_no_temperature:
        kwargs = {k: v for k, v in kwargs.items() if k != "temperature"}
    try:
        try:
            response = router.completion(model=starting_model, messages=messages, **kwargs)
        except litellm.BadRequestError as e:
            if "temperature" not in kwargs or not _is_temperature_deprecation(e):
                raise
            _confirmed_no_temperature.add(starting_model)
            retry_kwargs = {k: v for k, v in kwargs.items() if k != "temperature"}
            response = router.completion(model=starting_model, messages=messages, **retry_kwargs)
    except litellm.AuthenticationError as e:
        if getattr(e, "model", None) in _oauth_models:
            msg = str(e).lower()
            if "expired" in msg or "expir" in msg:
                raise RuntimeError(
                    "Your Claude OAuth token has expired. Run `claude setup-token` to generate "
                    "a new one and replace that key's secret in Settings."
                ) from e
            raise RuntimeError(
                "Claude OAuth authentication failed — the token may be malformed or revoked. "
                "Verify the token starts with 'sk-ant-oat' and run `claude setup-token` to "
                "generate a fresh one, then replace that key's secret in Settings."
            ) from e
        raise
    log_call(response.model or starting_model, _provider.get(response.model, "unknown"), response.usage)
    return response
