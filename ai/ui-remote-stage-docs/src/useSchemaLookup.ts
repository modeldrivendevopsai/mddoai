import { useCallback, useEffect, useRef, useState } from "react"
import type { SchemaCandidate } from "orchestrator-types"

// How long typing in the platform name must pause before the lookup runs, so
// one lookup (a model call) is made per name, not per keystroke. An
// engineering guess.
const FIND_DELAY_MS = 800

type Find = (platformName: string, documentationUrl?: string) => Promise<SchemaCandidate[]>

// The JSON Schemas found for a platform name, looked up a moment after the name
// stops changing. Only the latest lookup's answer is used, and none arrives
// after unmount. The documentation URL goes along as a hint but starts no lookup.
export function useSchemaLookup(platformName: string, documentationUrl: string, find: Find) {
  const [candidates, setCandidates] = useState<SchemaCandidate[] | null>(null)
  const [searching, setSearching] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const latest = useRef(0)
  const inputs = useRef({ documentationUrl, find })

  useEffect(() => {
    inputs.current = { documentationUrl, find }
  }, [documentationUrl, find])

  const lookUp = useCallback(async (lookup: number, name: string) => {
    const isLatest = () => lookup === latest.current
    try {
      const found = await inputs.current.find(name, inputs.current.documentationUrl.trim() || undefined)
      if (isLatest()) setCandidates(found)
    } catch (e) {
      if (isLatest()) setError(e instanceof Error ? e.message : String(e))
    } finally {
      if (isLatest()) setSearching(false)
    }
  }, [])

  useEffect(() => {
    const name = platformName.trim()
    const lookup = ++latest.current
    setCandidates(null)
    setError(null)
    setSearching(Boolean(name))
    if (!name) return
    const timer = setTimeout(() => void lookUp(lookup, name), FIND_DELAY_MS)
    return () => {
      clearTimeout(timer)
      latest.current++
    }
  }, [platformName, attempt, lookUp])

  const retry = useCallback(() => setAttempt((n) => n + 1), [])
  return { candidates, searching, error, retry }
}
