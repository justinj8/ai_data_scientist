import { KeyboardCode, type KeyboardCoordinateGetter, type UniqueIdentifier } from "@dnd-kit/core";
import { arrayMove } from "@dnd-kit/sortable";

/** Move `activeId` to where `overId` is. Returns `ids` itself when nothing moves. */
export function reorder<T extends UniqueIdentifier>(ids: T[], activeId: T, overId: T): T[] {
  const from = ids.indexOf(activeId);
  const to = ids.indexOf(overId);
  if (from === -1 || to === -1 || from === to) return ids;
  return arrayMove(ids, from, to);
}

const NEXT: readonly string[] = [KeyboardCode.Right, KeyboardCode.Down];
const PREVIOUS: readonly string[] = [KeyboardCode.Left, KeyboardCode.Up];

/**
 * Keyboard moves step through the board in reading order, one position per arrow press, rather than
 * jumping across masonry columns by geometry. The dragged card is centred on its target so the
 * closest-centre collision picks exactly that card, whatever the two cards' heights.
 */
export const boardKeyboardCoordinates: KeyboardCoordinateGetter = (event, { context }) => {
  const step = NEXT.includes(event.code) ? 1 : PREVIOUS.includes(event.code) ? -1 : 0;
  if (step === 0) return undefined;
  event.preventDefault();
  const { active, over, collisionRect, droppableRects } = context;
  if (!active || !collisionRect) return undefined;
  const items: UniqueIdentifier[] = active.data.current?.sortable?.items ?? [];
  const from = items.indexOf(over?.id ?? active.id);
  const target = items[from + step];
  const rect = target === undefined ? undefined : droppableRects.get(target);
  if (!rect) return undefined;
  return {
    x: rect.left + rect.width / 2 - collisionRect.width / 2,
    y: rect.top + rect.height / 2 - collisionRect.height / 2,
  };
};
