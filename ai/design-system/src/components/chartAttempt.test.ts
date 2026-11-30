import { describe, expect, it } from "vitest"
import { describe as wordsOf, dialogOf, learnedOf, outcomeOfCall, typedOf } from "./chartAttempt"
import type { ChartAttempt } from "./chartAttempt"

const attempt = (over: Partial<ChartAttempt> = {}): ChartAttempt => ({ number: 1, rounds: 3, outcome: "passed", ...over })

describe("describe", () => {
  it("reads every number a draft draws, in the order the box draws them, ending with the check", () => {
    const words = wordsOf(
      attempt({ number: 2, rounds: 1, given: [{ text: "a" }, { text: "b" }], learned: [{ text: "c", learned: true }], promoted: ["a"], mock: true })
    )

    expect(words).toBe("Draft 2 · 1 try · 2 typed by a person · 1 learned from a failed check · 1 made permanent · check passed · mock: no model called")
  })

  it("leaves out what a draft does not have, and the number when it is not known", () => {
    expect(wordsOf(attempt({ number: null, rounds: null, outcome: "none" }))).toBe("Draft · not checked")
  })
})

describe("dialogOf", () => {
  const drafts = [
    attempt({ number: 1, learned: [{ text: "Fix: one", learned: true }] }),
    attempt({ number: 2, given: [{ text: "typed", learned: false }], promoted: ["typed", "Fix: one"] }),
  ]

  it("is nothing for a draft that is no longer there, as when the drafts changed while a chip was open", () => {
    expect(dialogOf({ kind: "learned", index: 5 }, drafts, [])).toBeNull()
  })

  it("names the stage in the title when it is given one, and not otherwise", () => {
    expect(dialogOf({ kind: "learned", index: 0 }, drafts, [], "ATL")?.title).toBe("ATL · Fixes learned in draft 1")
    expect(dialogOf({ kind: "learned", index: 0 }, drafts, [])?.title).toBe("Fixes learned in draft 1")
  })

  it("says this draft when the draft has no number", () => {
    expect(dialogOf({ kind: "given", index: 0 }, [attempt({ number: null, given: [{ text: "x" }] })], [])?.title).toBe("Rules typed before this draft")
  })

  it("marks a rule a person made permanent after any draft, in the dialog of every draft that listed it", () => {
    const dialog = dialogOf({ kind: "given", index: 1 }, drafts, [])

    expect(dialog?.items).toEqual([{ text: "typed", learned: false, permanent: true }])
    // Draft 2's own list was made permanent after draft 2, and draft 1 learned the same fix.
    expect(dialogOf({ kind: "learned", index: 0 }, drafts, [])?.items).toEqual([{ text: "Fix: one", learned: true, permanent: true }])
  })

  it("marks nothing when no draft has a rule made permanent after it", () => {
    const plain = [attempt({ number: 1, learned: [{ text: "Fix: one", learned: true }] }), attempt({ number: 2 })]

    expect(dialogOf({ kind: "learned", index: 0 }, plain, [])?.items).toEqual([{ text: "Fix: one", learned: true, permanent: false }])
  })

  it("lists what was made permanent with where each rule came from, found among the stage's rules, and typed for one nobody listed", () => {
    const dialog = dialogOf({ kind: "permanent", index: 1 }, [...drafts.slice(0, 1), { ...drafts[1], promoted: ["Fix: one", "typed", "straight into the list"] }], [])

    expect(dialog?.items.map((item) => [item.text, item.learned])).toEqual([
      ["Fix: one", true],
      ["typed", false],
      ["straight into the list", false],
    ])
  })

  it("lists the waiting rules a person typed, as they are, and not fixes a call learned", () => {
    const waiting = [{ text: "next", learned: false }]

    expect(dialogOf({ kind: "waiting" }, [], waiting)?.items).toEqual(waiting)
    expect(dialogOf({ kind: "waiting" }, [], [...waiting, { text: "Fix: z", learned: true }])?.items).toEqual(waiting)
  })
})

describe("outcomeOfCall", () => {
  it("draws a result the validator judged as a passed or failed check, and one nothing checked as not checked", () => {
    expect(outcomeOfCall("valid", true)).toBe("passed")
    expect(outcomeOfCall("invalid", true)).toBe("failed")
    expect(outcomeOfCall("done", true)).toBe("none")
  })

  it("draws a call that raised as an error, unless an attempt was recorded for it, which makes it a failed check", () => {
    expect(outcomeOfCall("failed", false)).toBe("error")
    expect(outcomeOfCall("failed", true)).toBe("failed")
  })
})

describe("typedOf and learnedOf", () => {
  const person = { text: "typed", learned: false }
  const handedOver = { text: "Fix: handed over", learned: true }
  const own = { text: "Fix: own", learned: true }

  it("count as typed only what a person typed, wherever the rule was handed over", () => {
    expect(typedOf([person, handedOver])).toEqual([person])
    expect(typedOf(undefined)).toEqual([])
  })

  it("count as learned the draft's own fixes, after any a call that never ended taught before it", () => {
    expect(learnedOf(attempt({ given: [person, handedOver], learned: [own] }))).toEqual([handedOver, own])
    expect(learnedOf(attempt())).toEqual([])
  })
})
