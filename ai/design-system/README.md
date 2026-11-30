# design-system

The shared UI-primitive package for MDDOAI's frontend: shared components plus
`tokens.css` (the violet-brand color/spacing/typography custom properties
every component styles against). `src/index.ts`'s barrel export is the
current, authoritative list of what this package exports, don't rely on this
README (or any other doc) to enumerate it, that list changes independently
of this file. Ported verbatim (values only) from the real MDDOAI Design
System reference (`mddoai-design-system/project/` at the repo root — a set
of Claude-Design HTML/JSX prototypes to copy from, not an installable
package).

## Not a deployed service

Unlike every folder under `ai/` that runs as its own container, this one has
no Dockerfile and no port. It's a plain, non-published local npm package
(same category as `ai/clients/` on the Python side: real shared code, not a
service of its own). `ai/ui-host` and every `ai/ui-remote-*` package depend
on it directly via `"design-system": "file:../design-system"` in their own
`package.json`, so it's bundled into each consumer's own build, no runtime
dependency on a live container. See `ai/CLAUDE.md`'s folder-boundaries
section for why: a shared UI kit isn't an independently-owned feature (what
Module Federation is actually for), it's a dependency everything else needs
to render correctly at all, so making it a live remote would turn a handful
of small components into a single point of failure for the whole app.

## Local install caveat (Windows)

`file:` dependencies are npm-native (no workspace setup needed) but are
symlink-based. On Windows, symlink creation can need Developer Mode enabled
or an elevated shell, depending on the npm/Node version — if `npm install`
in a consuming package fails to link this one, that's the first thing to
check, not a real dependency problem.

## Changing it

In the Docker Compose stack, this package is built into every UI image
(`ui-host` and each `ui-remote-*`) when that image is built, together with its
own `node_modules`. The running containers only serve the built files. After
any change here, to its code or to its dependencies, rebuild every UI image
in your environment's folder (see `infra/README.md`):

```bash
docker compose up -d --build
```

Until then the containers keep serving what was built before.

## Multi-file component groups

Most components here are one flat `.tsx` file. A component whose own concerns are each real and
independently findable/testable (an editor with its own attachment list, version history, and
preview pane, say) gets a folder instead (`PromptBuilder/`, `AttemptsBrowser/`), one file per
concern plus an `index.tsx` that only composes them, still exported from the package's own barrel
the same as any flat component. This isn't a rule to split every component up front — most
components here have exactly one concern and stay one file — only for one that genuinely already
has several.

A component group like this stays manifest- and callback-driven, carrying no assumption about
which backend or which pipeline stage renders it: its own `types.ts` defines a local, structurally-
matching shape (a manifest plus a set of async callback props), never importing a backend-specific
package like `orchestrator-types` directly (see `ai/CLAUDE.md`'s folder-boundaries section for why
this package stays backend-agnostic). A consumer that legitimately depends on both this package and
a backend-specific one (an `ai/ui-remote-*` stage panel, say) is the adapter that wires the two
together, not this package itself.

## Drafts and rules

`AttemptsBrowser` draws a stage's drafts with `AttemptChart`: oldest first, left to right, onto a new line
when the space is full. A draft is a box, green when its check passed and red when it failed, with its
tries, a chip with the number of fixes it learned from its own failed checks (a wrench), and a tick or a
cross. An arrow joins each draft to the next, and a rule a person typed between two drafts sits on that
arrow as a person icon with its number. Rules a person made permanent after a draft show as an infinity
chip on it, and rules typed since the last draft hang off a dashed arrow after the last box. Every box
is the same size, and the arrow into a draft always stays on that draft's line, so the boxes line up in
columns however many lines there are. The chart has no legend or sentence: each number, mark and chip
has its words on hover, and a draft's hover also says when it was made, where that is known.

Pressing a chip opens `RulesDialog` (built on the generic `Dialog`): the rules behind that number as a
numbered list, each saying in words where it came from, with a Copy button that puts the numbered list on
the clipboard as text. A box is a button that selects its draft only when the consumer passes `onSelect`,
as the stage panels do. All of it takes plain props, with no stage or backend types, and the platform
screen uses the same chart.

The permanent rules inside `PromptBuilder` follow the same rule, since they can be dozens of long
entries: a fold with an infinity mark and a count, and open it shows each rule as its first sentence, cut after a
couple of lines, in a box that scrolls, each line opening to its whole text.

## `PromoteConstraintsAction`

A flat component following that same backend-agnostic principle: an editable-before-confirming
"Make permanent" action, taking only a prefilled
block of rules and a `onPromote` callback, no stage identity of its own. Rendered by `PromptBuilder` itself
(via `PromptDocument`'s own optional `promote` prop), directly above the "Permanent rules"
list it writes into, not by each stage panel separately: a stage panel only supplies the prefilled
block and its own real promote-constraints endpoint through `PromptBuilder`'s own `promote` prop
(see each stage panel's own README for which endpoint). Placing the button inside the same section
as the list it feeds is deliberate: a separate, distantly-placed button here read as its own
feature to a first-time user, with no visible connection to the list it actually changed.

## Repointing to a real published package later

`src/index.ts`'s own header comment names the plan: if/when an official
`mddoai-design-system` package is published for real, swap this package's
re-exports for that one and no consumer needs to change, they all already
just import from the package name `design-system`.
