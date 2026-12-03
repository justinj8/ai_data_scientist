import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";

/** One sidebar row: 5px 10px, radius 7, a quiet fill when active, an optional trailing count. */
export const SidebarItem = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & { active?: boolean; trailing?: ReactNode }
>(function SidebarItem({ active = false, trailing, children, className = "", ...rest }, ref) {
  return (
    <button
      ref={ref}
      type="button"
      aria-current={active ? "true" : undefined}
      className={`flex w-full min-w-0 items-center gap-2 rounded-[7px] px-2.5 py-[5px] text-left text-label outline-offset-0 transition-colors duration-100 ${
        active ? "bg-black/6 font-medium dark:bg-white/10" : "hover:bg-black/[0.035] dark:hover:bg-white/[0.06]"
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
