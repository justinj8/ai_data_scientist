/** What the file picker accepts, so dropped files follow the same rule. */
const ACCEPTED = /\.(csv|tsv|txt|xlsx|xlsm)$/i;

/** Splits dropped files into the ones Apollo reads (CSV, Excel) and the names of the rest. */
export function acceptedFiles(files: readonly File[]): { ok: File[]; skipped: string[] } {
  const ok = files.filter((f) => ACCEPTED.test(f.name));
  const skipped = files.filter((f) => !ACCEPTED.test(f.name)).map((f) => f.name);
  return { ok, skipped };
}
