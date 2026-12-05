import { isMac } from "../palette/openPalette";
import { Sheet } from "../ui/Sheet";
import { shortcutGroups } from "./shortcuts";

/** The keyboard shortcuts, grouped, each key drawn as a key cap. Opened with ? or from the command palette. */
export function ShortcutsSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const groups = shortcutGroups(isMac());
  return (
    <Sheet open={open} onOpenChange={(o) => !o && onClose()} title="Keyboard shortcuts" width={480}>
      <div className="space-y-5 pt-1">
        {groups.map((g) => (
          <section key={g.title} aria-label={g.title}>
            <h3 className="mb-1.5 text-[12px] leading-4 font-medium text-tertiary">{g.title}</h3>
            <dl className="divide-y divide-separator rounded-card bg-fill/60">
              {g.items.map((s) => (
                <div key={s.label} className="flex items-center justify-between gap-4 px-3 py-2">
                  <dt className="text-[13px] leading-[18px] text-label">{s.label}</dt>
                  <dd className="flex shrink-0 items-center gap-1">
                    {s.keys.map((k) => (
                      <kbd
                        key={k}
                        className="inline-flex h-[22px] min-w-[22px] items-center justify-center rounded-[6px] bg-surface px-1.5 font-sans text-[12px] leading-4 text-secondary shadow-[0_0_0_0.5px_var(--separator),0_1px_0_var(--separator)]"
                      >
                        {k}
                      </kbd>
                    ))}
                  </dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
      </div>
    </Sheet>
  );
}
