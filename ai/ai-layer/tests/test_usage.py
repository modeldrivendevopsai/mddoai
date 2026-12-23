"""Usage recording: the log itself, the callbacks that fill it from the
router's real attempts, and the /usage endpoint."""
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import litellm
from litellm import Router

from router.usage import AUTH, KEEP_DAYS, OTHER, RATE_LIMIT, UsageLog, error_type_of


def _log(tmp_path):
    return UsageLog(tmp_path / "keys.db")


def test_summary_counts_calls_failures_and_tokens_per_entry(tmp_path):
    log = _log(tmp_path)
    log.record("c_a", "groq/a", ok=True, input_tokens=10, output_tokens=5, latency_ms=100)
    log.record("c_a", "groq/a", ok=True, input_tokens=20, output_tokens=5, latency_ms=300)
    log.record("c_a", "groq/a", ok=False, error_type=RATE_LIMIT, error="429 slow down")
    log.record("c_b", "gemini/b", ok=False, error_type=AUTH, error="bad key")

    by_entry = {r["entry_id"]: r for r in log.summary(hours=24)}

    a = by_entry["c_a"]
    assert (a["calls"], a["succeeded"], a["rate_limited"], a["auth_failed"], a["other_failed"]) == (3, 2, 1, 0, 0)
    assert (a["input_tokens"], a["output_tokens"], a["avg_latency_ms"]) == (30, 10, 200)
    assert a["last_error"] == "429 slow down"
    assert by_entry["c_b"]["auth_failed"] == 1


def test_summary_only_counts_the_range_asked_for(tmp_path):
    log = _log(tmp_path)
    log.record("c_a", "groq/a", ok=True, at=datetime.now(timezone.utc) - timedelta(hours=30))
    log.record("c_a", "groq/a", ok=True)

    assert log.summary(hours=24)[0]["calls"] == 1
    assert log.summary(hours=48)[0]["calls"] == 2


def test_prune_drops_rows_older_than_kept(tmp_path):
    log = _log(tmp_path)
    log.record("c_a", "groq/a", ok=True, at=datetime.now(timezone.utc) - timedelta(days=40))
    log.record("c_a", "groq/a", ok=True)

    assert log.prune(keep_days=30) == 1
    assert log.summary(hours=24 * 60)[0]["calls"] == 1


def test_by_default_prune_keeps_keep_days_and_summary_covers_them(tmp_path):
    log = _log(tmp_path)
    log.record("c_a", "groq/a", ok=True, at=datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS + 1))
    log.record("c_a", "groq/a", ok=True, at=datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS - 1))

    assert log.prune() == 1
    assert log.summary()[0]["calls"] == 1


def test_long_errors_are_cut(tmp_path):
    log = _log(tmp_path)
    log.record("c_a", "groq/a", ok=False, error_type=OTHER, error="x" * 5000)

    assert len(log.summary(hours=1)[0]["last_error"]) == 300


def test_error_types_follow_litellms_exception_classes():
    assert error_type_of(litellm.RateLimitError(message="m", llm_provider="groq", model="a")) == RATE_LIMIT
    assert error_type_of(litellm.AuthenticationError(message="m", llm_provider="groq", model="a")) == AUTH
    assert error_type_of(RuntimeError("boom")) == OTHER
    assert error_type_of(None) == OTHER


def _router_module():
    import router.router as router_module
    return router_module


def test_callbacks_record_by_entry_id_and_scrub_the_key():
    rm = _router_module()
    start, end = datetime.now(), datetime.now() + timedelta(milliseconds=250)
    rm._record_success(
        {"model": "groq/a", "litellm_params": {"model_info": {"id": "c_cb_ok"}}},
        SimpleNamespace(usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3)), start, end,
    )
    rm._record_failure(
        {"model": "groq/a", "api_key": "gsk_secret_value_x", "litellm_params": {"model_info": {"id": "c_cb_ok"}},
         "exception": litellm.RateLimitError(message="limit for gsk_secret_value_x", llm_provider="groq", model="a")},
        None, start, end,
    )

    row = next(r for r in rm.usage.summary(hours=1) if r["entry_id"] == "c_cb_ok")
    assert (row["calls"], row["succeeded"], row["rate_limited"], row["input_tokens"]) == (2, 1, 1, 7)
    assert "gsk_secret_value_x" not in row["last_error"]


def test_callbacks_ignore_calls_that_are_not_chain_entries():
    rm = _router_module()
    before = rm.usage.summary(hours=1)
    rm._record_success({"model": "groq/a", "litellm_params": {}}, None, datetime.now(), datetime.now())
    assert rm.usage.summary(hours=1) == before


def test_a_real_fallback_records_the_failed_and_the_answering_entry():
    # A real Router run: the first deployment can't be reached, the second
    # answers with LiteLLM's built-in mock. LiteLLM fires the callbacks on its
    # own logging thread, so wait for them briefly.
    rm = _router_module()
    router = Router(
        model_list=[
            {"model_name": "c_fb_down", "litellm_params": {"model": "openai/x", "api_key": "k", "api_base": "http://127.0.0.1:9"},
             "model_info": {"id": "c_fb_down"}},
            {"model_name": "c_fb_up", "litellm_params": {"model": "gemini/y", "api_key": "k", "mock_response": "hello"},
             "model_info": {"id": "c_fb_up"}},
        ],
        fallbacks=[{"c_fb_down": ["c_fb_up"]}],
        num_retries=0,
    )
    router.completion(model="c_fb_down", messages=[{"role": "user", "content": "hi"}])

    deadline = time.time() + 5
    rows = {}
    while time.time() < deadline and len(rows) < 2:
        rows = {r["entry_id"]: r for r in rm.usage.summary(hours=1) if r["entry_id"].startswith("c_fb_")}
        time.sleep(0.1)
    assert rows["c_fb_down"]["succeeded"] == 0 and rows["c_fb_down"]["other_failed"] == 1
    assert rows["c_fb_up"]["succeeded"] == 1


def test_summary_counts_zero_not_null_when_nothing_failed(tmp_path):
    log = _log(tmp_path)
    log.record("c_a", "groq/a", ok=True, input_tokens=3, output_tokens=4, latency_ms=50)

    row = log.summary(hours=24)[0]

    assert (row["rate_limited"], row["auth_failed"], row["other_failed"]) == (0, 0, 0)
