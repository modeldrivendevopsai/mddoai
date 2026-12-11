"""What LiteLLM knows about providers and their models, for the add-key form.
Read from LiteLLM itself, so a LiteLLM upgrade brings new providers along."""
import litellm


def known_providers() -> list[str]:
    return sorted(str(getattr(p, "value", p)) for p in litellm.provider_list)


def suggested_models(provider: str) -> list[str]:
    """Chat models in LiteLLM's model table for this provider, as full
    "<provider>/<model>" strings the chain can use as they are."""
    models = set()
    for name, info in litellm.model_cost.items():
        if info.get("litellm_provider") != provider or info.get("mode") != "chat":
            continue
        models.add(name if name.startswith(f"{provider}/") else f"{provider}/{name}")
    return sorted(models)
