"""The docs stage's tools.

add_page_to_docs adds one specific page's real content onto the docs stage's
current pending output — an ADD, not a replace (see rerun_stage's own docstring
in pipeline_control.py for the contrast: a fresh/narrower/wider crawl goes
through rerun_stage instead, which REPLACES the whole output). Only offered
while docs is the pending stage (stages=["docs"] below).

find_schema looks up a platform's JSON Schema, a docs input that
start_pipeline takes, and changes nothing. It is offered at every stage, as
start_pipeline is.

Both are routed through cicd_platform_builder (POST /docs/extend, POST
/docs/schemas/find), not a direct clients/retrieval_client.py call:
orchestrator reaches every pipeline capability through cicd_platform_builder,
which keeps the record of every retrieval action a run makes and is the one
place last_output gets mutated. No local wrapper needed: each impl points
directly at cicd_platform_builder_client, since the tools' own parameters
already match the real endpoints'.
"""
import tool_calling
from clients import cicd_platform_builder_client


def get_tools() -> list["tool_calling.Tool"]:
    return [
        tool_calling.Tool(
            name="add_page_to_docs",
            stages=["docs"],
            description=(
                "Fetch one specific page the human already knows the URL of, and add its "
                "real content onto the docs stage's current pending output (retrieval's real "
                "POST /fetch/page, no crawling) — for when the crawl mostly succeeded but "
                "missed one known page. Does NOT replace or redo the existing crawl, it only "
                "appends; use rerun_stage instead for a fresh full crawl with different "
                "parameters. Only valid while docs is still pending review, not yet approved."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "The specific page URL to fetch and add."},
                    "force_refresh": {"type": "boolean", "description": "Redo the content cleanup instead of reusing a cached result. Pages are always fetched anew."},
                },
                "required": ["url"],
            },
            impl=cicd_platform_builder_client.add_page_to_docs,
        ),
        tool_calling.Tool(
            name="find_schema",
            description=(
                "Look up a CI/CD platform's JSON Schema, the machine-readable form of its "
                "pipeline file's syntax, in SchemaStore's catalog by the platform's name. Returns "
                "up to a few candidates, best first, each with a name, description, URL and "
                "source: 'schemastore' for SchemaStore's copy, 'external' for one hosted elsewhere, "
                "usually by the platform itself. No candidates means no schema fits. Changes "
                "nothing: to use one, pass its URL as "
                "start_pipeline's (or, on the docs stage, rerun_stage's) schema_url. A run with "
                "none is still checked: the generation stage looks up the best one itself."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "platform_name": {"type": "string", "description": "The platform's name, such as 'Woodpecker CI'."},
                    "documentation_url": {
                        "type": "string",
                        "description": "The platform's documentation URL, if known: it helps tell its pipeline file from its other files.",
                    },
                },
                "required": ["platform_name"],
            },
            impl=cicd_platform_builder_client.find_schemas,
        ),
    ]
