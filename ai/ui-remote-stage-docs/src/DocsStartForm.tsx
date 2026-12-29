import { useState } from "react"
import { Button } from "design-system"
import { CheckboxField, SelectField, TextField, NumberField, TextAreaField } from "./FormField"
import { PdfDropField, type KeptDocument } from "./PdfDropField"
import { SchemaPicker } from "./SchemaPicker"
import { isWebAddress } from "./webAddress"
import type { DocsOptions, SchemaCandidate, UploadedDocument } from "orchestrator-types"

interface DocsStartFormProps {
  onStart: (platformName: string, documentationUrl: string, docsOptions?: DocsOptions) => void
  onFindSchema: (platformName: string, documentationUrl?: string) => Promise<SchemaCandidate[]>
  // Uploads and reads a PDF of the documentation, the alternative to a URL.
  // Left out, the form offers the URL only.
  onUploadPdf?: (file: File) => Promise<UploadedDocument>
}

function parseExcludeUrls(text: string): string[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
}

// Mock skips the real crawl entirely on the backend, so requiring a real
// platform name/URL first is pointless busywork when
// you're just testing the rest of the integration. Used only as a fallback
// for whichever field is actually left blank (see handleSubmit) — a field
// the human did fill in is never overwritten, even with mock checked.
function randomMockPlatformName(): string {
  return `Mock Platform ${Math.random().toString(36).slice(2, 8)}`
}
const MOCK_DOCUMENTATION_URL = "https://example.com/mock-docs"

// What the docs stage's output is made of. The two with the schema need one.
type DocsSource = "crawl" | "crawl_and_schema" | "schema"
const DOCS_SOURCES: { value: DocsSource; label: string }[] = [
  { value: "crawl", label: "Crawled pages" },
  { value: "crawl_and_schema", label: "Crawled pages and schema" },
  { value: "schema", label: "Schema only" },
]

// Shown before any run exists (IntegrationScreen's !started branch) — not a
// generic "start a run" form, almost every field here is the docs stage's
// own real input: documentation URL + retrieval's own real retry/steer
// levers (hint, exclude URLs, max pages/depth, force refresh, mock) as an
// Advanced section, sent to orchestrator's own start-pipeline request
// alongside them, plus the platform's JSON Schema (SchemaPicker), which
// generation checks files against and which can be part, or all, of the
// documentation. The one field that ISN'T docs-specific is platform name
// (platform_description) — docs itself never reads it, but every later
// stage (PIM/PSM/...) falls back to
// it, so it's collected once here rather than re-asked per stage. Filed
// next to DocsStagePanel.tsx (its output-review counterpart), not merged
// into it: input-collection and output-review are different enough shapes
// that one function handling both would be doing two jobs.
export function DocsStartForm({ onStart, onFindSchema, onUploadPdf }: DocsStartFormProps) {
  const [platformName, setPlatformName] = useState("")
  const [documentationUrl, setDocumentationUrl] = useState("")
  // A run reads either a URL or an uploaded PDF: filling one disables the other.
  const [document, setDocument] = useState<KeptDocument | null>(null)
  const [maxPages, setMaxPages] = useState("")
  const [maxDepth, setMaxDepth] = useState("")
  const [hint, setHint] = useState("")
  const [excludeUrlsText, setExcludeUrlsText] = useState("")
  const [forceRefresh, setForceRefresh] = useState(false)
  const [mock, setMock] = useState(false)
  const [schemaUrl, setSchemaUrl] = useState("")
  const [schemaSearching, setSchemaSearching] = useState(false)
  const [docsSource, setDocsSource] = useState<DocsSource>("crawl")
  // Without a schema, the crawl is the only source there is.
  const source: DocsSource = schemaUrl.trim() ? docsSource : "crawl"
  const crawls = source !== "schema"
  const schemaUrlOk = !schemaUrl.trim() || isWebAddress(schemaUrl)
  // Mock doesn't need real input (see randomMockPlatformName() above), and
  // waits for no schema lookup: only require the fields when mock is off.
  const canSubmit =
    mock ||
    (!schemaSearching &&
      schemaUrlOk &&
      platformName.trim() &&
      (crawls ? documentationUrl.trim() || document : schemaUrl.trim()))
  // A cleared schema also clears the choice that needed one, so it does not come
  // back with the next schema.
  const changeSchemaUrl = (url: string) => {
    setSchemaUrl(url)
    if (!url.trim()) setDocsSource("crawl")
  }

  // The crawl's own steering, sent only when the run crawls a URL.
  const crawlOptions = (): DocsOptions => {
    const options: DocsOptions = {}
    if (maxPages) options.max_pages = Number(maxPages)
    if (maxDepth) options.max_depth = Number(maxDepth)
    if (hint.trim()) options.hint = hint.trim()
    const excludeUrls = parseExcludeUrls(excludeUrlsText)
    if (excludeUrls.length) options.exclude_urls = excludeUrls
    if (forceRefresh) options.force_refresh = true
    return options
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!canSubmit) return
    // Falls back to a random mock value only when the field is actually
    // blank — canSubmit above already guarantees that can only happen with
    // mock checked, so this never overwrites a real value the human typed.
    const finalPlatformName = platformName.trim() || randomMockPlatformName()
    // A schema still being looked up is not chosen yet: only a mock run, which
    // does not wait for the lookup, can start now, and it starts without one.
    const schema = schemaSearching ? "" : schemaUrl.trim()
    const crawlsNow = !schema || crawls
    // An uploaded PDF goes with an empty URL: the backend reads the PDF instead.
    const pdf = crawlsNow ? document : null
    const finalDocumentationUrl = crawlsNow && !pdf ? documentationUrl.trim() || MOCK_DOCUMENTATION_URL : ""
    const docsOptions: DocsOptions = {}
    if (pdf) docsOptions.document_upload = pdf.document_upload
    else if (crawlsNow) Object.assign(docsOptions, crawlOptions())
    if (mock) docsOptions.mock = true
    if (schema) {
      docsOptions.schema_url = schema
      if (crawlsNow) docsOptions.schema_in_docs = source === "crawl_and_schema"
      else docsOptions.crawl = false
    }
    onStart(finalPlatformName, finalDocumentationUrl, docsOptions)
  }

  return (
    <form
      onSubmit={handleSubmit}
      style={{
        display: "flex",
        flexDirection: "column",
        gap: "var(--space-4)",
        height: "100%",
        padding: "var(--space-4)",
        boxSizing: "border-box",
        overflowY: "auto",
        background: "var(--brand-faint)",
        border: "1px solid var(--border-default)",
        borderRadius: "var(--radius-md)",
      }}
    >
      <TextField
        label="Platform name"
        value={platformName}
        placeholder="TeamCity v0.9"
        onChange={setPlatformName}
      />
      <SchemaPicker
        platformName={platformName}
        documentationUrl={documentationUrl}
        schemaUrl={schemaUrl}
        onSchemaUrlChange={changeSchemaUrl}
        onSearchingChange={setSchemaSearching}
        onFind={onFindSchema}
      />
      {schemaUrl.trim() && (
        <SelectField
          label="Documentation"
          value={source}
          options={DOCS_SOURCES}
          onChange={(value) => setDocsSource(value as DocsSource)}
        />
      )}
      {crawls && (
        <TextField
          label="Documentation URL"
          value={documentationUrl}
          placeholder="https://www.jetbrains.com/help/teamcity/"
          onChange={setDocumentationUrl}
          disabled={document !== null}
        />
      )}
      {crawls && onUploadPdf && (
        <>
          <div
            aria-hidden
            style={{
              alignSelf: "center",
              fontFamily: "var(--font-sans)",
              fontSize: 13,
              color: "var(--text-muted)",
            }}
          >
            or
          </div>
          <PdfDropField
            document={document}
            onUpload={onUploadPdf}
            onChange={setDocument}
            disabled={documentationUrl.trim() !== ""}
          />
        </>
      )}

      <details>
        <summary
          style={{
            fontFamily: "var(--font-sans)",
            fontSize: 13,
            fontWeight: 600,
            cursor: "pointer",
            color: "var(--text-muted)",
          }}
        >
          Advanced
        </summary>
        <div style={{ display: "flex", flexDirection: "column", gap: 12, marginTop: 12 }}>
          {crawls && !document && (
            <>
              <div style={{ display: "flex", gap: 12 }}>
                <div style={{ flex: 1 }}>
                  <NumberField label="Max pages" value={maxPages} placeholder="15 (default)" onChange={setMaxPages} />
                </div>
                <div style={{ flex: 1 }}>
                  <NumberField label="Max depth" value={maxDepth} placeholder="5 (default)" onChange={setMaxDepth} />
                </div>
              </div>
              <TextField
                label="Hint (steer the crawl, or a new draft)"
                value={hint}
                placeholder="e.g. prioritize pages about triggers and secrets"
                onChange={setHint}
              />
              <TextAreaField
                label="Exclude URLs (one per line)"
                value={excludeUrlsText}
                placeholder="https://docs.example.com/ci/old-page/"
                onChange={setExcludeUrlsText}
              />
              <CheckboxField label="Force refresh (redo content cleanup)" checked={forceRefresh} onChange={setForceRefresh} />
            </>
          )}
          <CheckboxField
            label="Mock (no crawl and no model calls: every stage returns a fixed example, so rules change nothing)"
            checked={mock}
            onChange={setMock}
          />
        </div>
      </details>

      {/* No flex:1 spacer here: bottom-anchoring the button that way only
          holds up while all the content fits in the container's fixed
          height. Advanced's extra fields push past that, overflowY kicks
          in, and the spacer collapses to nothing — the button loses its
          breathing room. Flowing normally with the same gap as everything
          else keeps it consistent whether Advanced is open or not.
          flexShrink:0 matters once Advanced's fields push the form's total
          content past its fixed height: without it, the flex column shrinks
          every child (including this button) to try to fit before finally
          letting overflowY scroll — the same mechanism that shrank Button's
          own icon (see design-system/components/Button.tsx). */}
      <Button
        type="submit"
        variant="primary"
        size="md"
        disabled={!canSubmit}
        style={{ alignSelf: "flex-start", flexShrink: 0 }}
      >
        Start integration
      </Button>
    </form>
  )
}
