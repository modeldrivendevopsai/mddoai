// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { AttemptChart } from "./AttemptChart"
import type { ChartAttempt } from "./AttemptChart"

afterEach(cleanup)

const attempt = (over: Partial<ChartAttempt> = {}): ChartAttempt => ({
  number: 1,
  rounds: 5,
  outcome: "passed",
  ...over,
})

const rule = (text: string, learned = true) => ({ text, learned })

const drafts = (root: HTMLElement) => Array.from(root.querySelectorAll<HTMLElement>(".mdd-attempt-chart__draft"))
const links = (root: HTMLElement) => Array.from(root.querySelectorAll<HTMLElement>(".mdd-attempt-chart__link"))
const triesOf = (draft: Element) => draft.querySelector(".mdd-attempt-chart__tries")?.textContent

// Two drafts as a stage goes: the first learned three fixes and failed, a person typed a rule,
// and the second learned one fix and passed.
const STORY: ChartAttempt[] = [
  attempt({ number: 1, rounds: 11, outcome: "failed", learned: [rule("Fix: a"), rule("Fix: b"), rule("Fix: c")] }),
  attempt({ number: 2, rounds: 2, given: [rule("never use def", false)], learned: [rule("Fix: d")] }),
]

describe("AttemptChart: the row", () => {
  it("draws one box per draft, oldest first, each with its tries", () => {
    const { container } = render(<AttemptChart attempts={[attempt({ rounds: 7 }), attempt({ number: 2, rounds: 4 }), attempt({ number: 3, rounds: 1 })]} />)

    expect(drafts(container).map(triesOf)).toEqual(["7", "4", "1"])
  })

  it("draws the arrow into each box after the first, and none after the last", () => {
    const { container } = render(<AttemptChart attempts={[attempt(), attempt({ number: 2 }), attempt({ number: 3 })]} />)

    expect(container.querySelectorAll(".mdd-attempt-chart__head")).toHaveLength(2)
    expect(container.querySelector(".mdd-attempt-chart__row")?.lastElementChild?.querySelector(".mdd-attempt-chart__draft")).not.toBeNull()
  })

  it("keeps the room of an arrow before the first box, empty, so its box lines up with the ones after an arrow", () => {
    const { container } = render(<AttemptChart attempts={[attempt(), attempt({ number: 2 })]} />)

    const [before] = links(container)
    expect(before.children).toHaveLength(0)
    expect(before.getAttribute("aria-hidden")).toBe("true")
    expect(before.nextElementSibling).toBe(drafts(container)[0])
  })

  it("draws no draft number and no sentence: the row is boxes, arrows and chips", () => {
    const { container } = render(<AttemptChart attempts={STORY} />)

    expect(container.textContent).not.toContain("#")
    expect(container.querySelectorAll("p")).toHaveLength(0)
    expect(screen.queryByRole("dialog")).toBeNull()
  })

  it("tints each box by whether its check passed, failed, stopped on an error, or was not checked", () => {
    const { container } = render(
      <AttemptChart attempts={[attempt({ outcome: "passed" }), attempt({ outcome: "failed" }), attempt({ outcome: "error" }), attempt({ outcome: "none" })]} />
    )

    expect(drafts(container).map((d) => d.className.match(/is-(passed|failed|error|none)/)?.[1])).toEqual(["passed", "failed", "error", "none"])
  })

  it("ends a box with a tick, a cross or a warning, and nothing for a draft nothing checked", () => {
    const { container } = render(
      <AttemptChart attempts={[attempt({ outcome: "passed" }), attempt({ outcome: "failed" }), attempt({ outcome: "error" }), attempt({ outcome: "none" })]} />
    )

    const marks = drafts(container).map((d) => d.querySelector(".mdd-attempt-chart__mark svg")?.getAttribute("class")?.match(/lucide-([\w-]+)/)?.[1])
    expect(marks).toEqual(["check", "x", "triangle-alert", undefined])
  })

  it("keeps a dashed edge and a flask for a mock draft, since it called no model", () => {
    const { container } = render(<AttemptChart attempts={[attempt({ mock: true })]} />)

    expect(drafts(container)[0].classList.contains("is-mock")).toBe(true)
    expect(container.querySelector(".mdd-attempt-chart__mock")?.getAttribute("title")).toBe("mock: no model called")
  })

  it("shows the draft's number where there are no tries to show, for a stage with no loop", () => {
    const { container } = render(<AttemptChart attempts={[attempt({ number: 2, rounds: null })]} />)

    expect(triesOf(drafts(container)[0])).toBe("#2")
  })

  it("renders nothing for no drafts and nothing waiting", () => {
    const { container } = render(<AttemptChart attempts={[]} />)

    expect(container.firstChild).toBeNull()
  })
})

describe("AttemptChart: the chips", () => {
  it("shows what a draft learned as a wrench chip with its count, and none for a draft that learned nothing", () => {
    const { container } = render(<AttemptChart attempts={STORY.concat(attempt({ number: 3, rounds: 1 }))} />)

    const chips = drafts(container).map((d) => d.querySelector(".mdd-attempt-chart__chip")?.textContent ?? null)
    expect(chips).toEqual(["3", "1", null])
    expect(drafts(container)[0].querySelector(".mdd-attempt-chart__chip .lucide-wrench")).not.toBeNull()
  })

  it("shows the rules a person typed between two drafts as a person chip on the arrow, and nothing on an arrow with none", () => {
    const { container } = render(<AttemptChart attempts={STORY.concat(attempt({ number: 3, rounds: 1 }))} />)

    const onArrows = links(container).map((l) => l.querySelector(".mdd-attempt-chart__chip")?.textContent ?? null)
    expect(onArrows).toEqual([null, "1", null])
    expect(links(container)[1].querySelector(".lucide-user")).not.toBeNull()
  })

  it("puts an arrow with a chip before the first draft when a person typed something before it", () => {
    const { container } = render(<AttemptChart attempts={[attempt({ given: [rule("early", false)] })]} />)

    expect(links(container)).toHaveLength(1)
    expect(links(container)[0].nextElementSibling?.classList.contains("mdd-attempt-chart__draft")).toBe(true)
  })

  it("says in words on hover what each number counts", () => {
    const { container } = render(<AttemptChart attempts={STORY} />)

    expect(screen.getByTitle("11 tries")).toBeTruthy()
    expect(screen.getByTitle("3 learned from failed checks. Press to read them.")).toBeTruthy()
    expect(screen.getByTitle("1 learned from a failed check. Press to read it.")).toBeTruthy()
    expect(screen.getByTitle("1 typed by a person. Press to read it.")).toBeTruthy()
    expect(drafts(container)[1].getAttribute("title")).toBe("Draft 2 · 2 tries · 1 typed by a person · 1 learned from a failed check · check passed")
  })

  it("shows rules a person made permanent after a draft as an infinity chip, only on that draft", () => {
    const { container } = render(<AttemptChart attempts={[attempt({ promoted: ["keep this", "and this"] }), attempt({ number: 2 })]} />)

    expect(drafts(container).map((d) => d.querySelector(".mdd-attempt-chart__chip.is-permanent")?.textContent ?? null)).toEqual(["2", null])
    expect(container.querySelector(".mdd-attempt-chart__chip .lucide-infinity")).not.toBeNull()
  })

  it("hangs rules typed since the last draft off a dashed arrow with no head, so no draft is shown to have them", () => {
    const { container } = render(<AttemptChart attempts={[attempt()]} waiting={[rule("next time", false)]} />)

    const waiting = container.querySelector(".mdd-attempt-chart__link.is-waiting")
    expect(waiting?.querySelector(".mdd-attempt-chart__chip")?.textContent).toBe("1")
    expect(waiting?.querySelector(".mdd-attempt-chart__head")).toBeNull()
  })

  it("draws only the waiting chip for a stage that has no draft yet", () => {
    const { container } = render(<AttemptChart attempts={[]} waiting={[rule("next time", false)]} />)

    expect(drafts(container)).toHaveLength(0)
    expect(screen.getByRole("button", { name: /typed by a person/ })).toBeTruthy()
  })
})

describe("AttemptChart: the dialog", () => {
  it("opens a numbered list of what a draft learned when its wrench chip is pressed", () => {
    render(<AttemptChart attempts={STORY} label="ATL" />)

    fireEvent.click(screen.getByRole("button", { name: /^3 learned from failed checks/ }))

    const dialog = screen.getByRole("dialog", { name: "ATL · Fixes learned in draft 1" })
    expect(within(dialog).getAllByRole("listitem").map((li) => li.querySelector("p")?.textContent)).toEqual(["Fix: a", "Fix: b", "Fix: c"])
    expect(dialog.querySelector("ol")).not.toBeNull()
  })

  it("opens the rules a person typed before a draft when the chip on the arrow into it is pressed", () => {
    render(<AttemptChart attempts={STORY} />)

    fireEvent.click(screen.getByRole("button", { name: /typed by a person/ }))

    const dialog = screen.getByRole("dialog", { name: "Rules typed before draft 2" })
    expect(within(dialog).getByText("never use def")).toBeTruthy()
    expect(within(dialog).getByText("Typed by a person")).toBeTruthy()
    expect(within(dialog).queryByText("Fix: d")).toBeNull()
  })

  it("opens the rules typed since the last draft from the waiting chip", () => {
    render(<AttemptChart attempts={[attempt()]} waiting={[rule("one", false), rule("two", false)]} />)

    fireEvent.click(screen.getByRole("button", { name: /2 typed by a person/ }))

    const dialog = screen.getByRole("dialog", { name: "Rules typed since the last draft" })
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(2)
    expect(within(dialog).getByText("No draft has started with these yet.")).toBeTruthy()
  })

  it("marks a rule a person made permanent afterwards", () => {
    render(<AttemptChart attempts={[attempt({ learned: [rule("Fix: keep"), rule("Fix: drop")], promoted: ["Fix: keep"] })]} />)

    fireEvent.click(screen.getByRole("button", { name: /learned from failed checks/ }))

    expect(screen.getAllByText("Permanent: used in every draft")).toHaveLength(1)
  })

  it("opens the rules made permanent after a draft, saying where each came from", () => {
    render(
      <AttemptChart
        attempts={[attempt({ given: [rule("typed one", false)], learned: [rule("Fix: learned one")], promoted: ["Fix: learned one", "typed one", "typed straight into the list"] })]}
        label="PSM"
      />
    )

    fireEvent.click(screen.getByRole("button", { name: /^3 made permanent/ }))

    const dialog = screen.getByRole("dialog", { name: "PSM · Rules made permanent after draft 1" })
    const origins = Array.from(dialog.querySelectorAll("li"), (li) => li.querySelectorAll("p")[1]?.textContent)
    expect(origins).toEqual(["Learned from a failed check", "Typed by a person", "Typed by a person"])
    expect(within(dialog).getAllByText("Permanent: used in every draft")).toHaveLength(3)
  })

  it("closes on Escape, its close button, and a press outside it", () => {
    render(<AttemptChart attempts={STORY} />)
    const open = () => fireEvent.click(screen.getByRole("button", { name: /^3 learned/ }))

    open()
    fireEvent.keyDown(document, { key: "Escape" })
    expect(screen.queryByRole("dialog")).toBeNull()

    open()
    fireEvent.click(screen.getByRole("button", { name: "Close" }))
    expect(screen.queryByRole("dialog")).toBeNull()

    open()
    fireEvent.mouseDown(screen.getByRole("dialog").parentElement as HTMLElement)
    expect(screen.queryByRole("dialog")).toBeNull()
  })

  it("keeps the dialog open when something inside it is pressed", () => {
    render(<AttemptChart attempts={STORY} />)
    fireEvent.click(screen.getByRole("button", { name: /^3 learned/ }))

    fireEvent.mouseDown(screen.getByRole("dialog"))

    expect(screen.getByRole("dialog")).toBeTruthy()
  })

  it("is drawn outside the row of drafts", () => {
    const { container } = render(<AttemptChart attempts={STORY} />)
    fireEvent.click(screen.getByRole("button", { name: /^3 learned/ }))

    expect(container.querySelector(".mdd-attempt-chart__row")?.contains(screen.getByRole("dialog"))).toBe(false)
  })
})

describe("AttemptChart: many drafts", () => {
  const MANY = Array.from({ length: 10 }, (_, i) => attempt({ number: i + 1, rounds: 10 - i }))

  it("puts each draft with the arrow into it in one step, so a line break never parts them", () => {
    const { container } = render(<AttemptChart attempts={MANY} />)

    const steps = Array.from(container.querySelectorAll<HTMLElement>(".mdd-attempt-chart__step"))
    expect(steps).toHaveLength(10)
    steps.forEach((step) => {
      expect(step.querySelectorAll(".mdd-attempt-chart__link")).toHaveLength(1)
      expect(step.querySelectorAll(".mdd-attempt-chart__draft")).toHaveLength(1)
    })
  })

  it("keeps the arrow of rules waiting after the last draft in that draft's step", () => {
    const { container } = render(<AttemptChart attempts={MANY} waiting={[rule("next time", false)]} />)

    const steps = Array.from(container.querySelectorAll<HTMLElement>(".mdd-attempt-chart__step"))
    expect(steps.map((step) => step.querySelectorAll(".mdd-attempt-chart__link.is-waiting").length)).toEqual([0, 0, 0, 0, 0, 0, 0, 0, 0, 1])
  })
})

describe("AttemptChart: where a rule came from decides how it is counted", () => {
  // A call that never ended hands the fixes it learned to the next one, with what a person typed.
  const HANDED_OVER: ChartAttempt[] = [
    attempt({ number: 1, rounds: 3, outcome: "failed" }),
    attempt({ number: 2, rounds: 2, given: [rule("never use def", false), rule("Fix: from a call that never ended", true)], learned: [rule("Fix: d")] }),
  ]

  it("counts only what a person typed as typed, on the arrow and in words", () => {
    const { container } = render(<AttemptChart attempts={HANDED_OVER} />)

    expect(links(container)[1].querySelector(".mdd-attempt-chart__chip")?.textContent).toBe("1")
    expect(drafts(container)[1].getAttribute("title")).toContain("1 typed by a person")
  })

  it("counts a fix handed over with the fixes the draft learned", () => {
    const { container } = render(<AttemptChart attempts={HANDED_OVER} />)

    expect(drafts(container)[1].querySelector(".mdd-attempt-chart__chip.is-learned")?.textContent).toBe("2")
    fireEvent.click(screen.getByRole("button", { name: /^2 learned/ }))
    expect(within(screen.getByRole("dialog")).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      expect.stringContaining("Fix: from a call that never ended"),
      expect.stringContaining("Fix: d"),
    ])
  })

  it("lists only what a person typed in the dialog of the arrow", () => {
    const { container } = render(<AttemptChart attempts={HANDED_OVER} />)

    fireEvent.click(links(container)[1].querySelector("button") as HTMLElement)

    const lines = within(screen.getByRole("dialog")).getAllByRole("listitem")
    expect(lines).toHaveLength(1)
    expect(lines[0].textContent).toContain("never use def")
  })

  it("waits for a draft only with what a person typed, not with fixes a running call has learned", () => {
    const learnedOnly = render(<AttemptChart attempts={[]} waiting={[rule("Fix: learned while it ran", true)]} />)
    expect(learnedOnly.container.firstChild).toBeNull()
    cleanup()

    const { container } = render(<AttemptChart attempts={[attempt()]} waiting={[rule("Fix: z", true), rule("typed", false)]} />)
    expect(container.querySelector(".mdd-attempt-chart__link.is-waiting .mdd-attempt-chart__chip")?.textContent).toBe("1")
  })

  it("marks a rule permanent in every draft that has it, not only the draft it was made permanent after", () => {
    const { container } = render(
      <AttemptChart
        attempts={[
          attempt({ number: 1, learned: [rule("Fix: keep me")] }),
          attempt({ number: 2, promoted: ["Fix: keep me"] }),
        ]}
      />,
    )

    fireEvent.click(drafts(container)[0].querySelector(".mdd-attempt-chart__chip.is-learned") as HTMLElement)

    expect(within(screen.getByRole("dialog")).getByText("Permanent: used in every draft")).toBeTruthy()
  })
})

describe("AttemptChart: when a draft was made", () => {
  it("says it on hover, after the check", () => {
    const at = "2026-11-30T14:05:00Z"
    const { container } = render(<AttemptChart attempts={[attempt({ at })]} />)

    expect(drafts(container)[0].getAttribute("title")).toBe(`Draft 1 · 5 tries · check passed · ${new Date(at).toLocaleString()}`)
  })

  it("says nothing of it when the date cannot be read", () => {
    const { container } = render(<AttemptChart attempts={[attempt({ at: "not a date" })]} />)

    expect(drafts(container)[0].getAttribute("title")).toBe("Draft 1 · 5 tries · check passed")
  })
})

describe("AttemptChart: pressing a box", () => {
  it("draws a box that is not a button when nothing was given to select it", () => {
    const { container } = render(<AttemptChart attempts={STORY} />)

    expect(container.querySelector(".mdd-attempt-chart__select")).toBeNull()
    expect(screen.getAllByRole("group", { name: /^Draft / })).toHaveLength(2)
  })

  it("makes each box a button that selects it, marked when selected", () => {
    const onSelect = vi.fn()
    render(<AttemptChart attempts={STORY} selected={1} onSelect={onSelect} />)

    fireEvent.click(screen.getByRole("button", { name: /^Draft 1/ }))

    expect(onSelect).toHaveBeenCalledWith(0)
    expect(screen.getByRole("button", { name: /^Draft 2/ }).getAttribute("aria-pressed")).toBe("true")
    expect(screen.getByRole("button", { name: /^Draft 1/ }).getAttribute("aria-pressed")).toBe("false")
  })

  it("does not select a box when a chip on it is pressed", () => {
    const onSelect = vi.fn()
    render(<AttemptChart attempts={STORY} onSelect={onSelect} />)

    fireEvent.click(screen.getByRole("button", { name: /^3 learned/ }))

    expect(onSelect).not.toHaveBeenCalled()
    expect(screen.getByRole("dialog")).toBeTruthy()
  })
})
