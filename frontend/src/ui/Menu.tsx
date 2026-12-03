import * as ContextMenu from "@radix-ui/react-context-menu";
import * as Dropdown from "@radix-ui/react-dropdown-menu";
import type { ReactNode } from "react";

export interface MenuItem {
  label: string;
  /** Runs when the item is chosen. Optional for link items. */
  onSelect?: () => void;
  /** Renders the item as a link (for downloads and exports). */
  href?: string;
  /** With `href`: download the target instead of navigating to it. */
  download?: boolean;
  icon?: ReactNode;
  destructive?: boolean;
  disabled?: boolean;
}

const CONTENT =
  "material hairline shadow-float z-50 min-w-[180px] rounded-card p-1 text-[14px] leading-[19px] text-label";
const ITEM =
  "flex cursor-default select-none items-center gap-2 rounded-control px-2.5 py-1.5 outline-none data-[disabled]:opacity-40 data-[highlighted]:bg-accent data-[highlighted]:text-white";

function itemClass(destructive?: boolean) {
  return `${ITEM} ${destructive ? "text-red" : ""}`;
}

/** Click-triggered menu. `children` is the trigger element. */
export function Menu({
  items,
  children,
  align = "end",
  onCloseAutoFocus,
}: {
  items: MenuItem[];
  children: ReactNode;
  align?: "start" | "center" | "end";
  /** Call `event.preventDefault()` to keep focus where an item's action moved it. */
  onCloseAutoFocus?: (event: Event) => void;
}) {
  return (
    <Dropdown.Root>
      <Dropdown.Trigger asChild>{children}</Dropdown.Trigger>
      <Dropdown.Portal>
        <Dropdown.Content
          align={align}
          sideOffset={6}
          onCloseAutoFocus={onCloseAutoFocus}
          className={CONTENT}
          style={{ animation: "ui-pop-in 120ms ease-out" }}
        >
          {items.map((it) => (
            <Dropdown.Item
              key={it.label}
              asChild={it.href !== undefined}
              disabled={it.disabled}
              onSelect={it.onSelect}
              className={itemClass(it.destructive)}
            >
              {it.href !== undefined ? (
                <a href={it.href} download={it.download || undefined}>
                  {it.icon}
                  {it.label}
                </a>
              ) : (
                <>
                  {it.icon}
                  {it.label}
                </>
              )}
            </Dropdown.Item>
          ))}
        </Dropdown.Content>
      </Dropdown.Portal>
    </Dropdown.Root>
  );
}

/** Right-click menu. `children` is the area that opens it. */
export function ContextMenuArea({
  items,
  children,
  onCloseAutoFocus,
}: {
  items: MenuItem[];
  children: ReactNode;
  /** Call `event.preventDefault()` to keep focus where an item's action moved it. */
  onCloseAutoFocus?: (event: Event) => void;
}) {
  return (
    <ContextMenu.Root>
      <ContextMenu.Trigger asChild>{children}</ContextMenu.Trigger>
      <ContextMenu.Portal>
        <ContextMenu.Content onCloseAutoFocus={onCloseAutoFocus} className={CONTENT} style={{ animation: "ui-pop-in 120ms ease-out" }}>
          {items.map((it) => (
            <ContextMenu.Item key={it.label} disabled={it.disabled} onSelect={it.onSelect} className={itemClass(it.destructive)}>
              {it.icon}
              {it.label}
            </ContextMenu.Item>
          ))}
        </ContextMenu.Content>
      </ContextMenu.Portal>
    </ContextMenu.Root>
  );
}
