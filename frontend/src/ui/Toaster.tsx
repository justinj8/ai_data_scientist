import { Toaster as Sonner } from "sonner";

/**
 * Toasts, bottom-center, in the app's own material: a translucent 14 px card with a hairline, the system
 * font and the accent for its action (Undo, Open Board). Colors come from the tokens, so dark mode follows
 * the theme without sonner's own theme. Offset keeps them above the Ask composer.
 */
export function Toaster() {
  return (
    <Sonner
      position="bottom-center"
      offset={{ bottom: 96 }}
      mobileOffset={{ bottom: 96 }}
      gap={8}
      style={{ fontFamily: "var(--font-system)" }}
      toastOptions={{
        unstyled: true,
        classNames: {
          toast:
            "material hairline shadow-float flex w-[min(356px,92vw)] items-center gap-3 rounded-card py-[10px] pr-[10px] pl-4 text-[14px] leading-[19px] text-label",
          content: "min-w-0 flex-1",
          title: "font-medium",
          description: "text-[13px] leading-[18px] text-secondary",
          icon: "shrink-0",
          actionButton:
            "ml-auto inline-flex h-7 shrink-0 items-center rounded-full px-3 text-[13px] leading-[18px] font-medium text-accent transition-colors duration-150 hover:bg-fill",
          cancelButton:
            "inline-flex h-7 shrink-0 items-center rounded-full px-3 text-[13px] leading-[18px] text-secondary hover:bg-fill",
          error: "[&_[data-icon]]:text-red",
        },
      }}
    />
  );
}
