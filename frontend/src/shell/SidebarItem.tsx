import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";

/** One sidebar row: 5px 10px, radius 9, a brighter pane of glass when active, an optional trailing count. */
export const SidebarItem = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & { active?: boolean; trailing?: ReactNode }
>(function SidebarItem({ active = false, trailing, children, className = "", ...rest }, ref) {
  return (
    <button
      ref={ref}
      type="button"
      aria-current={active ? "true" : undefined}
      className={`flex w-full min-w-0 items-center gap-2 rounded-[9px] px-2.5 py-[5px] text-left text-label outline-offset-0 transition-colors duration-100 ${
        active
          ? "bg-white/70 font-medium shadow-[0_1px_2px_rgba(14,36,66,0.08)] dark:bg-white/[0.13] dark:shadow-[inset_0_0.5px_0_rgba(255,255,255,0.14)]"
          : "hover:bg-white/40 dark:hover:bg-white/[0.07]"
      } ${className}`}
      {...rest}
    >
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {trailing != null && <span className="tabular shrink-0 text-[12px] font-normal text-tertiary">{trailing}</span>}
    </button>
  );
});

export function SectionHeader({ id, children, action }: { id: string; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex h-6 items-center px-2.5">
      <h2 id={id} className="flex-1 text-[11px] font-semibold text-tertiary">
        {children}
      </h2>
      {action}
    </div>
  );
}
