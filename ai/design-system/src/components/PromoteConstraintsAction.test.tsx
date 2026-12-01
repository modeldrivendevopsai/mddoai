// @vitest-environment jsdom
//
// Regression test: "Make permanent" must not submit the same
// constraints twice for a rapid double-click before the first request's own
// promise resolves - see PromoteConstraintsAction.tsx's own `promoting` guard.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { PromoteConstraintsAction } from "./PromoteConstraintsAction"

afterEach(cleanup)

describe("PromoteConstraintsAction", () => {
  it("disables Make permanent while a promote request is still in flight", async () => {
    let resolvePromote: (() => void) | undefined
    const onPromote = vi.fn(
      () =>
        new Promise<string[]>((resolve) => {
          resolvePromote = () => resolve([])
        })
    )

    render(<PromoteConstraintsAction initialConstraintsBlock="- Fix: use camelCase" onPromote={onPromote} />)

    fireEvent.click(await screen.findByText("Make permanent"))
    const confirmButton = await screen.findByText("Make permanent")

    fireEvent.click(confirmButton)
    // A disabled native button doesn't fire click at all - a second,
    // rapid click while the first request is still pending must be a no-op.
    fireEvent.click(screen.getByText("Making permanent…"))

    resolvePromote?.()
    await screen.findByText("Make permanent")

    expect(onPromote).toHaveBeenCalledTimes(1)
  })

  it("says why when the rules could not be made permanent, and keeps the box and what was written", async () => {
    const onPromote = vi.fn().mockRejectedValueOnce(new Error("The agent could not be reached")).mockResolvedValue([])
    render(<PromoteConstraintsAction initialConstraintsBlock="- Fix: use camelCase" onPromote={onPromote} />)

    fireEvent.click(await screen.findByText("Make permanent"))
    fireEvent.click(await screen.findByText("Make permanent"))

    expect((await screen.findByRole("alert")).textContent).toBe("The agent could not be reached")
    expect((screen.getByLabelText("Rules to make permanent, one per line") as HTMLTextAreaElement).value).toBe("- Fix: use camelCase")

    // Pressing it again tries again, and the reason goes away once it worked.
    fireEvent.click(screen.getByText("Make permanent"))
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull())
    expect(onPromote).toHaveBeenCalledTimes(2)
    expect(screen.queryByLabelText("Rules to make permanent, one per line")).toBeNull()
  })
})
