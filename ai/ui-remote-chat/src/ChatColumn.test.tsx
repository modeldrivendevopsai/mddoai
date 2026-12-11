// @vitest-environment jsdom
//
// What the chat shows while a message is answered in the background, and
// when answering it failed.
import { cleanup, render, screen } from "@testing-library/react"
import type { OrchestratorEvent, Provider } from "orchestrator-types"
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { ChatColumn } from "./ChatColumn"

function renderChat(props: { events?: OrchestratorEvent[]; replying?: boolean; readOnly?: boolean; providers?: Provider[] }) {
  return render(
    <ChatColumn
      events={props.events ?? []}
      busy={false}
      model={null}
      providers={props.providers ?? []}
      onSend={vi.fn()}
      onModelChange={vi.fn()}
      replying={props.replying}
      readOnly={props.readOnly}
    />
  )
}

// jsdom has no layout, so no scrolling; the chat scrolls to new events.
beforeAll(() => {
  Element.prototype.scrollTo = vi.fn()
})

afterEach(cleanup)

describe("ChatColumn", () => {
  it("offers the chain entries that are switched on, by their key's name and model", () => {
    renderChat({
      providers: [
        { name: "c_1", label: "Gemini free · gemini/gemini-2.5-flash", tier: "gemini", available: true },
        { name: "c_2", label: "Groq · groq/llama-3.3-70b", tier: "groq", available: false },
      ],
    })

    const options = screen.getAllByRole("option").map((o) => [(o as HTMLOptionElement).value, o.textContent])
    expect(options).toEqual([
      ["auto", "Auto"],
      ["c_1", "Gemini free · gemini/gemini-2.5-flash"],
    ])
  })

  it("says the Orchestrator is replying and holds the input until it is done", () => {
    renderChat({ replying: true })

    expect(screen.getByText("Orchestrator is replying…")).toBeTruthy()
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).disabled).toBe(true)
  })

  it("takes input again once the reply is in", () => {
    renderChat({ replying: false })

    expect(screen.queryByText("Orchestrator is replying…")).toBeNull()
    expect((screen.getByRole("textbox") as HTMLTextAreaElement).disabled).toBe(false)
  })

  it("does not show the replying line on a read-only past run", () => {
    renderChat({ replying: true, readOnly: true })

    expect(screen.queryByText("Orchestrator is replying…")).toBeNull()
  })

  it("marks a failed reply with its error", () => {
    const failed: OrchestratorEvent = {
      type: "message_failed",
      stage: "psm",
      timestamp: 0,
      data: { error: "all providers exhausted" },
    }
    renderChat({ events: [failed] })

    expect(screen.getByText("Reply failed: psm")).toBeTruthy()
    expect(screen.getByText(/all providers exhausted/)).toBeTruthy()
  })

  it("labels a fix the validator produced differently from a correction a person typed", () => {
    const typed: OrchestratorEvent = { type: "constraint_added", stage: "atl", timestamp: 0, data: { constraint: "Use kebab-case" } }
    const learned: OrchestratorEvent = {
      type: "constraint_added",
      stage: "atl",
      timestamp: 1,
      data: { constraint: "Fix: dangling reference", source: "validation" },
    }
    renderChat({ events: [typed, learned] })

    expect(screen.getByText("Rule added: atl")).toBeTruthy()
    expect(screen.getByText("Rule learned: atl")).toBeTruthy()
  })

  it("lets a long unbroken name in a message break, so the chip stays inside the chat", () => {
    const name = "ASMModule.DockerContainer2Service(com.mddoai.metamodel.pim.pimMM.impl.DockerContainerImpl)"
    const failed: OrchestratorEvent = { type: "call_failed", stage: "atl", timestamp: 0, data: { error: `Operation not found: ${name}` } }
    renderChat({ events: [failed] })

    const summary = screen.getByText(`Operation not found: ${name}`)
    expect(summary.style.overflowWrap).toBe("anywhere")
    expect((summary.parentElement as HTMLElement).style.minWidth).toBe("0px")
  })

  it("shows where a forked run was forked and from which run", () => {
    const forked: OrchestratorEvent = {
      type: "forked_from",
      stage: "psm",
      timestamp: 0,
      data: { source_run_id: "c2eb61ee4f20466c" },
    }
    renderChat({ events: [forked] })

    expect(screen.getByText("Forked at: psm")).toBeTruthy()
    expect(screen.getByText("From run c2eb61ee4f20466c")).toBeTruthy()
  })

  it("shows an event type it does not know as a plain chip, and keeps the rest of the chat", () => {
    // The backend can record a type before this chat learns it.
    const unknown = { type: "something_new", stage: "atl", timestamp: 0 } as unknown as OrchestratorEvent
    const reply: OrchestratorEvent = { type: "message", stage: null, timestamp: 1, text: "Still here." }
    renderChat({ events: [unknown, reply] })

    expect(screen.getByText("something new: atl")).toBeTruthy()
    expect(screen.getByText("Still here.")).toBeTruthy()
  })

  it("does not let a type named like an Object method, or a missing type, stop the chat", () => {
    const methodNamed = { type: "constructor", stage: "atl", timestamp: 0 } as unknown as OrchestratorEvent
    const noType = { stage: null, timestamp: 1 } as unknown as OrchestratorEvent
    const reply: OrchestratorEvent = { type: "message", stage: null, timestamp: 2, text: "Still here." }
    renderChat({ events: [methodNamed, noType, reply] })

    expect(screen.getByText("constructor: atl")).toBeTruthy()
    expect(screen.getByText("unknown event")).toBeTruthy()
    expect(screen.getByText("Still here.")).toBeTruthy()
  })
})
