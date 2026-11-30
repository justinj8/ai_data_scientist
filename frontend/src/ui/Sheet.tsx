import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import type { ReactNode } from "react";

export interface SheetProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Required: names the dialog for assistive technology. */
  title: string;
  description?: string;
  children: ReactNode;
}

export function Sheet({ open, onOpenChange, title, description, children }: SheetProps) {
  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay
          className="fixed inset-0 z-40 bg-[var(--backdrop)]"
          style={{ animation: "ui-fade-in 200ms ease-out" }}
        />
        <Dialog.Content
          className="material hairline shadow-float fixed inset-x-0 bottom-0 z-50 mx-auto flex max-h-[88vh] w-full max-w-[720px] flex-col rounded-t-sheet bg-raised text-label outline-none sm:bottom-auto sm:top-[8vh] sm:rounded-sheet"
          style={{ animation: "ui-sheet-in 240ms cubic-bezier(0.2, 0.9, 0.3, 1)" }}
        >
          <div className="flex items-center justify-between gap-3 px-5 pt-4 pb-2">
            <Dialog.Title className="t-headline">{title}</Dialog.Title>
            <Dialog.Close
              aria-label="Close"
              className="inline-flex h-7 w-7 items-center justify-center rounded-full bg-fill text-secondary hover:text-label"
            >
              <X size={14} strokeWidth={1.75} />
            </Dialog.Close>
          </div>
          {description ? (
            <Dialog.Description className="t-callout px-5 text-secondary">{description}</Dialog.Description>
          ) : (
            <Dialog.Description className="sr-only">{title}</Dialog.Description>
          )}
          <div className="min-h-0 flex-1 overflow-auto px-5 pt-2 pb-5">{children}</div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
