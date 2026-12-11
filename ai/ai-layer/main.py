from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from routes.settings import router as settings_router
from router.router import AUTO, NoChainConfigured, chain_names, chat, reload_chain, store  # noqa: F401 (reload_chain: used by tests)

app = FastAPI(title="MDDOAI AI Layer")
app.include_router(settings_router)


class ChatRequest(BaseModel):
    messages: list[dict]
    model: str | None = None
    tools: list[dict] | None = None
    tool_choice: str | None = None
    temperature: float | None = None


class ChatResponse(BaseModel):
    content: str | None
    model: str
    tool_calls: list[dict] | None = None


class Provider(BaseModel):
    # One chain entry. `name` is the entry's id, what /chat's `model` names to
    # start the chain there; `label` is for people.
    name: str
    label: str
    # The LiteLLM provider, such as groq. Kept under this name for existing callers.
    tier: str
    # False for an entry that is switched off: listed so a UI can show the
    # whole chain, but /chat refuses to start from it.
    available: bool


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/providers", response_model=list[Provider])
def providers():
    callable_now = set(chain_names())
    return [
        {
            "name": e["id"],
            "label": f"{e['key_label']} · {e['model']}",
            "tier": e["provider"],
            "available": e["id"] in callable_now,
        }
        for e in store.list_chain()
    ]


@app.post("/chat", response_model=ChatResponse)
def chat_endpoint(request: ChatRequest):
    valid_names = set(chain_names())
    if request.model is not None and request.model != AUTO and request.model not in valid_names:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown model '{request.model}'. Valid options: {sorted(valid_names)} or '{AUTO}'.",
        )
    kwargs = {}
    if request.tools is not None:
        kwargs["tools"] = request.tools
    if request.tool_choice is not None:
        kwargs["tool_choice"] = request.tool_choice
    if request.temperature is not None:
        kwargs["temperature"] = request.temperature
    try:
        response = chat(request.messages, model=request.model, **kwargs)
        message = response.choices[0].message
        tool_calls = None
        if message.tool_calls:
            tool_calls = [
                {"function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in message.tool_calls
            ]
        return {"content": message.content, "model": response.model, "tool_calls": tool_calls}
    except NoChainConfigured as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
