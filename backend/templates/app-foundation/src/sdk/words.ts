/**
 * Texts the application shows later, said where they are written.
 *
 * The app's word table (App settings → Languages) can only translate a text it
 * lists, and it lists what a page shows between its tags. A message kept for
 * later — an error put into state, a problem a server page says, the reason an
 * API route sends back — is a string somewhere else, so it was never listed and
 * stayed in the app's own language. `toShow("…")` returns the text as it is and
 * marks it as one the person will read; where it is shown, the table's word
 * for it is shown instead. No "use client": a server page and an API route can
 * mark their texts too.
 */
export function toShow(text: string): string {
  return text;
}
