/** Why the server refused, in its own words, where the person is looking. */
export function FormError({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-sm text-destructive">
      {error instanceof Error && error.message ? error.message : "That could not be saved. Try again."}
    </p>
  );
}
