// @vitest-environment jsdom
//
// The Settings screen: the chain ai-layer tries from top to bottom, and the
// keys it uses. Only the data boundary and the visual primitives are mocked: the
// primitives have their own tests inside design-system, and its own copy of
// react (a symlinked file: dependency) would load a second React instance under Vitest.
import type { ButtonHTMLAttributes, ReactNode } from "react"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import type { ApiKey, ChainEntry, UsageRow } from "orchestrator-types"
import SettingsScreen from "./SettingsScreen"
import * as orchestrator from "@/services/orchestrator.service"

vi.mock("design-system", () => ({
  Button: ({ children, variant: _variant, size: _size, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: string; size?: string }) => (
    <button type="button" {...rest}>
      {children}
    </button>
  ),
  Icon: () => null,
  StatusPill: ({ children }: { children: ReactNode }) => <span>{children}</span>,
}))

vi.mock("@/services/orchestrator.service", () => ({
  listKeys: vi.fn(),
  listChain: vi.fn(),
  addKey: vi.fn(),
  changeKey: vi.fn(),
  deleteKey: vi.fn(),
  addEntry: vi.fn(),
  changeEntry: vi.fn(),
  deleteEntry: vi.fn(),
  reorderChain: vi.fn(),
  testChainEntry: vi.fn(),
  getProviderTypes: vi.fn(),
  getProviderModels: vi.fn(),
  getUsage: vi.fn(),
}))

afterEach(cleanup)

const key = (id: string, provider: string, label: string, hint = "...abcd"): ApiKey => ({
  id,
  provider,
  label,
  hint,
  added_by: "",
  created_at: "2026-12-10T00:00:00+00:00",
  readable: true,
})

const entry = (id: string, k: ApiKey, model: string, position: number, enabled = true): ChainEntry => ({
  id,
  key_id: k.id,
  model,
  enabled,
  position,
  key_label: k.label,
  provider: k.provider,
  hint: k.hint,
  readable: k.readable,
})

const GEMINI = key("k_g", "gemini", "Gemini free")
const GROQ = key("k_q", "groq", "Groq", "")
const CHAIN = [
  entry("c_1", GEMINI, "gemini/gemini-3.1-flash-lite", 0),
  entry("c_2", GEMINI, "gemini/gemini-3.5-flash-lite", 1),
  entry("c_3", GROQ, "groq/llama-3.3-70b", 2),
]

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(orchestrator.listKeys).mockResolvedValue([GEMINI, GROQ])
  vi.mocked(orchestrator.listChain).mockResolvedValue(CHAIN)
  vi.mocked(orchestrator.getProviderTypes).mockResolvedValue(["anthropic", "gemini", "groq"])
  vi.mocked(orchestrator.getProviderModels).mockResolvedValue(["gemini/gemini-2.5-flash"])
  vi.mocked(orchestrator.getUsage).mockResolvedValue([])
})

const usage = (entry_id: string, model: string, counts: Partial<UsageRow> = {}): UsageRow => ({
  entry_id,
  model,
  calls: 0,
  succeeded: 0,
  rate_limited: 0,
  auth_failed: 0,
  other_failed: 0,
  input_tokens: 0,
  output_tokens: 0,
  avg_latency_ms: null,
  last_error_at: null,
  last_error: null,
  key_label: "Gemini free",
  in_chain: true,
  ...counts,
})

function renderScreen(onBack: () => void = () => undefined) {
  return render(<SettingsScreen onBack={onBack} />)
}

// The row whose own header (a model, or a key's name) is `name`.
const row = (name: string) => screen.getByRole("rowheader", { name }).closest("tr") as HTMLElement

describe("SettingsScreen", () => {
  it("lists the chain top to bottom, each model with its key, and the keys with how many entries use them", async () => {
    renderScreen()

    await screen.findByText("gemini/gemini-3.1-flash-lite")
    const models = screen.getAllByRole("rowheader").map((cell) => cell.textContent)
    expect(models.slice(0, 3)).toEqual([
      "gemini/gemini-3.1-flash-lite",
      "gemini/gemini-3.5-flash-lite",
      "groq/llama-3.3-70b",
    ])
    expect(within(row("Gemini free")).getByText("2 entries")).toBeTruthy()
    expect(within(row("Groq")).getByText("1 entry")).toBeTruthy()
    // A key too short to show any of says so, and no secret is ever shown.
    expect(within(row("Groq")).getByText("hidden")).toBeTruthy()
  })

  it("marks a key saved under another encryption key, and every entry using it, as unreadable", async () => {
    const lost = { ...GROQ, readable: false }
    vi.mocked(orchestrator.listKeys).mockResolvedValue([GEMINI, lost])
    vi.mocked(orchestrator.listChain).mockResolvedValue([CHAIN[0], CHAIN[1], entry("c_3", lost, "groq/llama-3.3-70b", 2)])
    renderScreen()

    await screen.findByText("groq/llama-3.3-70b")
    expect(within(row("Groq")).getByText("Unreadable")).toBeTruthy()
    expect(within(row("groq/llama-3.3-70b")).getByText("Unreadable")).toBeTruthy()
    expect(within(row("Gemini free")).queryByText("Unreadable")).toBeNull()
  })

  it("moves an entry down by sending the whole new order", async () => {
    vi.mocked(orchestrator.reorderChain).mockResolvedValue([])
    renderScreen()

    fireEvent.click(await screen.findByRole("button", { name: "Move gemini/gemini-3.1-flash-lite down" }))

    await waitFor(() => expect(orchestrator.reorderChain).toHaveBeenCalledWith(["c_2", "c_1", "c_3"]))
    // Loaded again after the change, so the screen shows what ai-layer now has.
    await waitFor(() => expect(orchestrator.listChain).toHaveBeenCalledTimes(2))
  })

  it("cannot move the top entry up or the bottom one down", async () => {
    renderScreen()

    const up = await screen.findByRole("button", { name: "Move gemini/gemini-3.1-flash-lite up" })
    const down = screen.getByRole("button", { name: "Move groq/llama-3.3-70b down" })
    expect((up as HTMLButtonElement).disabled).toBe(true)
    expect((down as HTMLButtonElement).disabled).toBe(true)
  })

  it("switches an entry off and on with its switch", async () => {
    vi.mocked(orchestrator.changeEntry).mockResolvedValue(CHAIN[2])
    renderScreen()

    const toggle = await screen.findByRole("switch", { name: "Use groq/llama-3.3-70b" })
    expect(toggle.getAttribute("aria-checked")).toBe("true")
    fireEvent.click(toggle)

    await waitFor(() => expect(orchestrator.changeEntry).toHaveBeenCalledWith("c_3", { enabled: false }))
  })

  it("warns when every entry is off, since every call would fail", async () => {
    vi.mocked(orchestrator.listChain).mockResolvedValue(CHAIN.map((e) => ({ ...e, enabled: false })))
    renderScreen()

    expect((await screen.findByRole("alert")).textContent).toMatch(/Every entry is switched off/)
  })

  it("says the chain is empty, and that every call fails, when it is", async () => {
    vi.mocked(orchestrator.listChain).mockResolvedValue([])
    renderScreen()

    expect(await screen.findByText(/The chain is empty/)).toBeTruthy()
  })

  it("asks before removing an entry, and keeps it on Keep", async () => {
    vi.mocked(orchestrator.deleteEntry).mockResolvedValue(undefined)
    renderScreen()

    fireEvent.click(await screen.findByRole("button", { name: "Remove groq/llama-3.3-70b from the chain" }))
    fireEvent.click(screen.getByRole("button", { name: "Keep" }))
    expect(orchestrator.deleteEntry).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole("button", { name: "Remove groq/llama-3.3-70b from the chain" }))
    fireEvent.click(within(row("groq/llama-3.3-70b")).getByRole("button", { name: "Remove" }))
    await waitFor(() => expect(orchestrator.deleteEntry).toHaveBeenCalledWith("c_3"))
  })

  it("tests an entry and shows the provider's reason when it fails", async () => {
    vi.mocked(orchestrator.testChainEntry).mockResolvedValue({ ok: false, error: "429 quota exceeded" })
    renderScreen()

    fireEvent.click(await screen.findByRole("button", { name: "Test groq/llama-3.3-70b" }))

    expect(await screen.findByText("Failed")).toBeTruthy()
    expect(screen.getByText("429 quota exceeded")).toBeTruthy()
  })

  it("adds a model to the chain with the chosen key, and shows why ai-layer refused one", async () => {
    vi.mocked(orchestrator.addEntry)
      .mockRejectedValueOnce(new Error("The test call failed: model not found"))
      .mockResolvedValueOnce(CHAIN[0])
    renderScreen()

    fireEvent.change(await screen.findByLabelText("Key"), { target: { value: "k_g" } })
    fireEvent.change(screen.getByLabelText("Model"), { target: { value: "gemini/nope" } })
    fireEvent.click(screen.getByRole("button", { name: "Add to chain" }))

    expect((await screen.findByText(/model not found/)).textContent).toBe("The test call failed: model not found")
    expect(orchestrator.addEntry).toHaveBeenCalledWith("k_g", "gemini/nope")
    await waitFor(() => expect(orchestrator.getProviderModels).toHaveBeenCalledWith("gemini"))

    fireEvent.change(screen.getByLabelText("Model"), { target: { value: "gemini/gemini-2.5-flash" } })
    fireEvent.click(screen.getByRole("button", { name: "Add to chain" }))
    expect(await screen.findByText("gemini/gemini-2.5-flash was added at the bottom of the chain.")).toBeTruthy()
  })

  it("adds a key, and the add-to-chain form starts on it", async () => {
    const added = key("k_new", "anthropic", "Claude work")
    vi.mocked(orchestrator.addKey).mockResolvedValue(added)
    renderScreen()

    // The providers come from LiteLLM; a value can only be picked once its option is there.
    await screen.findByRole("option", { name: "anthropic" })
    fireEvent.change(screen.getByLabelText("Provider"), { target: { value: "anthropic" } })
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: " Claude work " } })
    fireEvent.change(screen.getByLabelText("API key"), { target: { value: "sk-secret-value" } })
    vi.mocked(orchestrator.listKeys).mockResolvedValue([GEMINI, GROQ, added])
    fireEvent.click(screen.getByRole("button", { name: "Add key" }))

    await waitFor(() => expect(orchestrator.addKey).toHaveBeenCalledWith("anthropic", "Claude work", "sk-secret-value"))
    await waitFor(() => expect((screen.getByLabelText("Key") as HTMLSelectElement).value).toBe("k_new"))
    expect((screen.getByLabelText("API key") as HTMLInputElement).value).toBe("")
  })

  it("asks before deleting a key, and says how many chain entries go with it", async () => {
    vi.mocked(orchestrator.deleteKey).mockResolvedValue(undefined)
    renderScreen()

    fireEvent.click(await screen.findByRole("button", { name: "Delete Gemini free" }))
    expect(screen.getByText("Delete this key and its 2 chain entries?")).toBeTruthy()
    fireEvent.click(within(row("Gemini free")).getByRole("button", { name: "Delete" }))

    await waitFor(() => expect(orchestrator.deleteKey).toHaveBeenCalledWith("k_g"))
  })

  it("replaces a key's secret in place", async () => {
    vi.mocked(orchestrator.changeKey).mockResolvedValue(GROQ)
    renderScreen()

    fireEvent.click(await screen.findByRole("button", { name: "Replace key of Groq" }))
    fireEvent.change(screen.getByLabelText("New key"), { target: { value: "gsk-new" } })
    fireEvent.click(screen.getByRole("button", { name: "Save" }))

    await waitFor(() => expect(orchestrator.changeKey).toHaveBeenCalledWith("k_q", { secret: "gsk-new" }))
    await waitFor(() => expect(screen.queryByLabelText("New key")).toBeNull())
  })

  it("says why the settings could not load, and loads them again on Try again", async () => {
    vi.mocked(orchestrator.listKeys).mockRejectedValueOnce(new Error("The settings cannot be reached right now"))
    renderScreen()

    expect((await screen.findByRole("alert")).textContent).toMatch(/cannot be reached/)
    fireEvent.click(screen.getByRole("button", { name: "Try again" }))
    expect(await screen.findByText("gemini/gemini-3.1-flash-lite")).toBeTruthy()
  })

  it("goes back to the start screen from its header", async () => {
    const onBack = vi.fn()
    renderScreen(onBack)

    fireEvent.click(screen.getByRole("button", { name: /Settings/ }))
    expect(onBack).toHaveBeenCalled()
    await screen.findByText("gemini/gemini-3.1-flash-lite")
  })

  describe("usage", () => {
    it("shows each entry's calls, rate limits and tokens in chain order, with a total", async () => {
      vi.mocked(orchestrator.getUsage).mockResolvedValue([
        usage("c_3", "groq/llama-3.3-70b", { calls: 2, succeeded: 2, input_tokens: 40, output_tokens: 9, avg_latency_ms: 800, key_label: "Groq" }),
        usage("c_1", "gemini-3.1-flash-lite", {
          calls: 5,
          succeeded: 2,
          rate_limited: 3,
          input_tokens: 1200,
          output_tokens: 300,
          avg_latency_ms: 5428,
          last_error_at: new Date(Date.now() - 5 * 60 * 1000).toISOString(),
          last_error: "429 quota exceeded",
        }),
      ])
      renderScreen()

      const table = (await screen.findByText("Last error")).closest("table") as HTMLElement
      const models = within(table).getAllByRole("rowheader").map((cell) => cell.textContent)
      // Named as the chain names them, with their provider.
      expect(models).toEqual(["gemini/gemini-3.1-flash-liteGemini free", "groq/llama-3.3-70bGroq"])
      const top = within(table).getAllByRole("row")[1]
      expect(within(top).getByText("1,200 / 300")).toBeTruthy()
      expect(within(top).getByText("5.4 s")).toBeTruthy()
      expect(within(top).getByText("429 quota exceeded")).toBeTruthy()
      expect(within(top).getByText("5 minutes ago")).toBeTruthy()
      expect(screen.getByText("7 calls, 3 rate limited, 0 other failures.")).toBeTruthy()
      expect(orchestrator.getUsage).toHaveBeenCalledWith(24)
    })

    it("asks for the range picked, and again on Refresh", async () => {
      renderScreen()

      expect(await screen.findByText("No calls in this range yet.")).toBeTruthy()
      fireEvent.click(screen.getByRole("button", { name: "Last 7 days" }))
      await waitFor(() => expect(orchestrator.getUsage).toHaveBeenLastCalledWith(168))
      expect(screen.getByRole("button", { name: "Last 7 days" }).getAttribute("aria-pressed")).toBe("true")

      fireEvent.click(screen.getByRole("button", { name: "Refresh" }))
      await waitFor(() => expect(orchestrator.getUsage).toHaveBeenCalledTimes(3))

      // How long ai-layer keeps the usage is set there only: this range asks for all of it.
      fireEvent.click(screen.getByRole("button", { name: "Everything kept" }))
      await waitFor(() => expect(orchestrator.getUsage).toHaveBeenLastCalledWith(null))
    })

    it("marks an entry removed from the chain since", async () => {
      vi.mocked(orchestrator.getUsage).mockResolvedValue([
        usage("c_gone", "openai/gpt-4o-mini", { calls: 1, other_failed: 1, key_label: null, in_chain: false }),
      ])
      renderScreen()

      expect(await screen.findByText("Removed from the chain")).toBeTruthy()
    })

    it("says why the usage could not load without hiding the rest of the page", async () => {
      vi.mocked(orchestrator.getUsage).mockRejectedValue(new Error("The settings cannot be reached right now"))
      renderScreen()

      expect(await screen.findByText(/cannot be reached/)).toBeTruthy()
      expect(screen.getByText("gemini/gemini-3.1-flash-lite")).toBeTruthy()
    })
  })
})
