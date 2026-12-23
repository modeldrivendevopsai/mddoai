"""The keys and the chain, managed at runtime: what the Settings screen calls,
through the orchestrator. Every change rebuilds the router at once, so the
next request uses the new chain without a restart. No response carries a
secret; keys come back with only their last few characters as a hint."""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from router.entry_check import try_entry
from router.key_store import NotFound, SecretUnreadable
from router.providers import known_providers, suggested_models
from router.router import reload_chain, store, usage
from router.usage import KEEP_DAYS

router = APIRouter()


class NewKey(BaseModel):
    provider: str = Field(min_length=1)
    label: str = Field(min_length=1)
    secret: str = Field(min_length=1)
    added_by: str = ""


class KeyChange(BaseModel):
    label: str | None = Field(default=None, min_length=1)
    secret: str | None = Field(default=None, min_length=1)


class NewEntry(BaseModel):
    key_id: str
    model: str = Field(min_length=1)
    # Counted from 0, the top of the chain. Left out, the entry goes to the bottom.
    position: int | None = Field(default=None, ge=0)
    # Makes one tiny real call through the entry first and refuses it if that
    # fails, so a wrong key or model name never lands in the chain unnoticed.
    test_first: bool = True


class EntryChange(BaseModel):
    enabled: bool | None = None
    model: str | None = Field(default=None, min_length=1)


class Order(BaseModel):
    entry_ids: list[str]


def _not_found(e: NotFound) -> HTTPException:
    return HTTPException(status_code=404, detail=str(e))


@router.get("/provider-types")
def provider_types():
    """Every provider LiteLLM supports, for the add-key form's dropdown."""
    return known_providers()


@router.get("/provider-types/{provider}/models")
def provider_models(provider: str):
    """Chat model names LiteLLM knows for one provider, as suggestions: any
    model string is accepted, since providers add models faster than
    LiteLLM's table does."""
    return suggested_models(provider)


@router.get("/keys")
def list_keys():
    return store.list_keys()


@router.post("/keys", status_code=201)
def add_key(body: NewKey):
    return store.add_key(body.provider, body.label, body.secret, added_by=body.added_by)


@router.patch("/keys/{key_id}")
def change_key(key_id: str, body: KeyChange):
    try:
        key = store.update_key(key_id, label=body.label, secret=body.secret)
    except NotFound as e:
        raise _not_found(e)
    reload_chain()
    return key


@router.delete("/keys/{key_id}", status_code=204)
def delete_key(key_id: str):
    """Deletes the key and every chain entry that uses it."""
    try:
        store.delete_key(key_id)
    except NotFound as e:
        raise _not_found(e)
    reload_chain()


@router.get("/chain")
def list_chain():
    return store.list_chain()


@router.post("/chain", status_code=201)
def add_entry(body: NewEntry):
    try:
        store.check_entry(body.key_id, body.model)
        if body.test_first:
            result = try_entry(store.secret_for(body.key_id), body.model)
            if not result["ok"]:
                raise HTTPException(status_code=422, detail=f"The test call failed: {result['error']}")
        entry = store.add_entry(body.key_id, body.model, position=body.position)
    except NotFound as e:
        raise _not_found(e)
    except (ValueError, SecretUnreadable) as e:
        raise HTTPException(status_code=422, detail=str(e))
    reload_chain()
    return entry


@router.patch("/chain/{entry_id}")
def change_entry(entry_id: str, body: EntryChange):
    try:
        entry = store.update_entry(entry_id, enabled=body.enabled, model=body.model)
    except NotFound as e:
        raise _not_found(e)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    reload_chain()
    return entry


@router.delete("/chain/{entry_id}", status_code=204)
def delete_entry(entry_id: str):
    try:
        store.delete_entry(entry_id)
    except NotFound as e:
        raise _not_found(e)
    reload_chain()


@router.put("/chain/order")
def reorder(body: Order):
    try:
        chain = store.reorder(body.entry_ids)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    reload_chain()
    return chain


@router.post("/chain/{entry_id}/test")
def test_chain_entry(entry_id: str):
    """One tiny real call through this entry alone, no fallback."""
    try:
        entry = store.get_entry(entry_id)
        secret = store.secret_for(entry["key_id"])
    except NotFound as e:
        raise _not_found(e)
    except SecretUnreadable as e:
        return {"ok": False, "error": str(e)}
    return try_entry(secret, entry["model"])


@router.get("/usage")
def usage_summary(hours: int | None = Query(default=None, ge=1, le=KEEP_DAYS * 24)):
    """Per chain entry over the last `hours`, or all that is kept (KEEP_DAYS)
    when none is given: calls, failures by type (rate limit, auth, other),
    tokens, average latency and the latest error. Each
    row carries the entry's current label and model; an entry deleted since
    still shows, with its id only."""
    labels = {e["id"]: e for e in store.list_chain()}
    rows = []
    for row in usage.summary(hours or KEEP_DAYS * 24):
        entry = labels.get(row["entry_id"])
        rows.append({**row, "key_label": entry["key_label"] if entry else None, "in_chain": entry is not None})
    return rows
