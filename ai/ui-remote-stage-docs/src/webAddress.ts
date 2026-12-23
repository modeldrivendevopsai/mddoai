// Whether text is an http or https address, as a schema's URL has to be.
export function isWebAddress(text: string): boolean {
  try {
    const { protocol } = new URL(text.trim())
    return protocol === "http:" || protocol === "https:"
  } catch {
    return false
  }
}
