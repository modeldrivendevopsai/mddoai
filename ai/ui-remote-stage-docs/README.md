# ui-remote-stage-docs

A Module Federation remote: its own image and container, exposing one piece of
`ai/ui-host`'s integration screen for that host to load at runtime as a federated import, never a
source import. See `ai/ui-host/CLAUDE.md`'s Docker section for the shared Module Federation
mechanics every `ui-remote-*` package follows (how the browser loads this package's
`remoteEntry.js` through `ui-host`'s proxy, the `VITE_REMOTE_*_URL` and `PUBLIC_PATH` wiring,
why there's no `depends_on` between this package and `ui-host`), and `ai/CLAUDE.md`'s
folder-boundaries section for the `ui-` naming convention.

## What this exposes

`DocsStagePanel` (the docs stage's output review, which keeps the run's URL or PDF on screen through `DocsSource.tsx`: another one can be swapped in for a new draft before docs is approved, and the fields stay, disabled, after) and `DocsStartForm` (its own `FormField.tsx` primitives and `PdfDropField.tsx`, the "drop PDF here, or browse" alternative to a documentation URL, internal to this package) — the one thing shown *before* any run exists, since almost every field it collects is the docs stage's own real retrieval input. The one asymmetric remote: every other stage exposes a single panel, this one exposes two.

`DocsStartForm` includes `SchemaPicker.tsx`, the run's platform JSON Schema. Once the platform name is typed, it calls the host's `onFindSchema` prop by itself and picks the best match. Its list offers the other matches or a URL of one's own, and has no entry that turns the check off. When nothing is found there is no list, only a field for a schema's URL, which may stay empty. A URL typed by hand is kept when the platform name changes, and Start waits for a web address (http or https) in it. Generation checks against the chosen schema, or looks one up itself when none was given.

With a schema chosen, the form also asks what the documentation is made of: crawled pages (the default), the schema, or both. A run on the schema alone needs no documentation URL and has no crawl options.

## Type sharing

This package depends on `orchestrator-types` (`ai/orchestrator-types`) via an ordinary local
`"file:../orchestrator-types"` npm dependency, the same mechanism as the `design-system` dependency
below, for the type-only REST/event contract every `ui-remote-*` package and `ui-host` need. Zero
runtime cost (types erase at compile time). This replaced an earlier hand-synced copy of these types
per package — `@module-federation/vite`'s own automatic type-generation plugin failed in this
environment (see `vite.config.ts`'s own `dts: false` comment), and hand-syncing had already caused
real drift, see `ai/orchestrator-types/README.md`.

Contract used here: `StageId`, `STAGES`, `OrchestratorEvent`, `OrchestratorEventType`, `SchemaCandidate`, plus `DocsOptions` (also from `orchestrator-types`, the same type `ai/ui-host/src/services/orchestrator.service.ts` imports, no longer a separate hand-synced copy).

## Design system

Depends on `design-system` (`ai/design-system`) via an ordinary local `"file:../design-system"`
npm dependency, bundled into this package's own build at build time — not a second Module
Federation remote. See `ai/design-system/README.md` for why, and its own Windows-symlink npm
install caveat.

## Develop

```bash
npm install
npm run dev
```

Serves this remote alone at [http://localhost:5176](http://localhost:5176) — visiting that
URL directly loads a plain placeholder page (`index.html`/`src/main.tsx`), not a real UI; the
actual runtime consumer is `ai/ui-host`, loading this package's exposed component(s) into its own
page. That placeholder exists only because a plain `vite build` needs an HTML entry point.

## Build

```bash
npm run build
```

## Docker

`docker compose up --build` in an environment's folder (see `infra/README.md`) builds this package into static files and serves them with
nginx's stock configuration. It publishes no port: the browser loads it through `ai/ui-host`'s
proxy at `/remotes/stage-docs/`, and it is built with that path as its Vite `base` (the
`PUBLIC_PATH` build argument in `docker-compose.yml`), so its own files are requested under it
too. A change here takes `docker compose up -d --build ui-remote-stage-docs`; the page picks it up on
its next load, without rebuilding `ui-host`. See `ai/ui-host/CLAUDE.md`'s Docker section for the
full Module Federation topology.
