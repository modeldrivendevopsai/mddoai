import { useEffect, useState } from "react"
import type { SchemaCandidate } from "orchestrator-types"

// The list entry that shows the URL field, for a schema the lookup did not find.
export const OTHER = "other"

// How the schema was chosen. A new lookup answer replaces only an automatic
// choice, or a picked match it no longer lists.
type Choice = "auto" | "picked" | "other"

interface SchemaChoiceInputs {
  platformName: string
  candidates: SchemaCandidate[] | null
  error: string | null
  schemaUrl: string
  onSchemaUrlChange: (url: string) => void
}

// Which schema the run uses, from the lookup's answer and the person's own
// choices: a match picked from the list, or a URL typed by hand.
export function useSchemaChoice({ platformName, candidates, error, schemaUrl, onSchemaUrlChange }: SchemaChoiceInputs) {
  const [choice, setChoice] = useState<Choice>("auto")

  // A new answer, a failed lookup or a cleared name changes the schema here; the
  // person's own choices are made in choose() and typeUrl(). Deliberately not run
  // on every choice. A cleared name drops even a typed URL: its field is hidden
  // then, and a URL nobody can see would still be sent.
  useEffect(() => {
    const ownUrl = choice === "other"
    const pickStillListed = choice === "picked" && Boolean(candidates?.some((c) => c.url === schemaUrl))
    if (!platformName.trim() || (error && !ownUrl)) {
      setChoice("auto")
      onSchemaUrlChange("")
    } else if (candidates && !ownUrl && !pickStillListed) {
      setChoice("auto")
      onSchemaUrlChange(candidates[0]?.url ?? "")
    }
  }, [candidates, error, platformName])

  const choose = (value: string) => {
    setChoice(value === OTHER ? "other" : "picked")
    onSchemaUrlChange(value === OTHER ? "" : value)
  }

  // A URL typed by hand is the person's own choice, which a later lookup answer
  // does not replace. Emptied with no list to go back to, it is no choice at all,
  // so the next answer can fill it in.
  const typeUrl = (url: string) => {
    const hasList = Boolean(candidates?.length)
    setChoice(url.trim() || hasList ? "other" : "auto")
    onSchemaUrlChange(url)
  }

  return { choice, choose, typeUrl }
}
