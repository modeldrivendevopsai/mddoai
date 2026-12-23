# ai/data

The starting platforms and prompt constraints, and a layout for the stack's other folders. Each folder is its own setting in `config.env` (see [Where files live](../README.md#where-files-live)), so it can be anywhere.

```
platforms/             the platforms, a folder per version such as 1.2.0 (a starting platform ships here)
prompts/<agent>/       each prompt agent's prompt constraints, kept by the journal (starting configs ship here)
attachments/<agent>/   files uploaded to an agent, kept by the journal
workspace/             the models you pick from
runs/                  every platform integration run
chats/                 the chat of each run
pipelines/             the pipelines generated so far, kept by the journal
ai-layer/              ai-layer's LLM keys (encrypted), model chain and usage, in keys.db
```

Git tracks the platform files and the starting prompt constraints, as `.gitignore` here says. Everything else here is git-ignored. `ai-layer/` holds secrets, even if encrypted: keep it out of git and readable by you only.
