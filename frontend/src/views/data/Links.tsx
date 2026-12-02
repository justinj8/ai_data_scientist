import type { MapCard, MapEndpoint, MapLink } from "../../api/types";
import { focusRing } from "../combine/controls";
import { CARD_W, columnAnchorY, curve, endpointKey, HEADER_H, loop, midpoint, pathOf, type Bezier, type Point, type Positions } from "./layout";

export interface LinksProps {
  cards: Map<string, MapCard>;
  links: MapLink[];
  positions: Positions;
  expanded: ReadonlySet<string>;
  /** The combined dataset's name, for the line's label. */
  datasetName: (id: string) => string;
  /** Edit the dataset a line belongs to; `at` is the line's middle on the canvas. */
  onEdit: (datasetId: string, at: Point) => void;
  /** The dataset whose popover is open: its lines are drawn a touch stronger. */
  active?: string | null;
  /** Whether a dataset joins or stacks, when known (a broken join can have no key lines left to show it). */
  kindOf?: (id: string) => "join" | "stack" | undefined;
}

type Drawn = { link: MapLink; d: string; mid: Point; label: string | null };

/** A line between two cards: out of the facing sides, or looping out to the right when the cards share a column. */
function between(a: Point, ay: number, b: Point, by: number): Bezier {
  if (Math.abs(a.x - b.x) < CARD_W) return loop({ x: a.x + CARD_W, y: a.y + ay }, { x: b.x + CARD_W, y: b.y + by });
  return a.x < b.x
    ? curve({ x: a.x + CARD_W, y: a.y + ay }, { x: b.x, y: b.y + by })
    : curve({ x: a.x, y: a.y + ay }, { x: b.x + CARD_W, y: b.y + by });
}

const tableLabel = (cards: Map<string, MapCard>, e: MapEndpoint) => cards.get(endpointKey(e))?.name ?? e.table;

/**
 * The lines of the map: accent curves between a join's key columns, dashed curves from each input to its
 * combined dataset. The lines are drawn in SVG; each line that edits a dataset also gets a small focusable
 * button at its middle, listed in reading order (top to bottom, then left to right).
 */
export function Links({ cards, links, positions, expanded, datasetName, onEdit, active, kindOf }: LinksProps) {
  const keyed = new Set(links.filter((l) => l.kind === "key").map((l) => l.dataset_id));
  const joins = (id: string) => (kindOf?.(id) ?? (keyed.has(id) ? "join" : "stack")) === "join";
  const drawn: Drawn[] = [];
  for (const link of links) {
    const from = cards.get(endpointKey(link.from));
    const to = cards.get(endpointKey(link.to));
    const a = positions[endpointKey(link.from)];
    const b = positions[endpointKey(link.to)];
    // Only between two cards on the map: a line to a card that is gone (a removed source) would dangle.
    if (!from || !to || !a || !b) continue;
    const name = datasetName(link.dataset_id);
    let bz: Bezier;
    let label: string | null = null;
    if (link.kind === "key") {
      bz = between(
        a,
        columnAnchorY(from, link.from.column, expanded.has(endpointKey(link.from))),
        b,
        columnAnchorY(to, link.to.column, expanded.has(endpointKey(link.to))),
      );
      const l = `${tableLabel(cards, link.from)}.${link.from.key ?? link.from.column}`;
      const r = `${tableLabel(cards, link.to)}.${link.to.key ?? link.to.column}`;
      label = `${name}: ${l} to ${r}`;
    } else {
      bz = between(a, HEADER_H / 2, b, HEADER_H / 2);
      // A stack's lines go card to card and edit it; a join is edited from its key lines (or its card's menu).
      if (!joins(link.dataset_id)) label = `${name}: ${tableLabel(cards, link.from)} stacked into ${name}`;
    }
    drawn.push({ link, d: pathOf(bz), mid: midpoint(bz), label });
  }
  const buttons = drawn
    .filter((x) => x.label)
    .sort((x, y) => Math.round(x.mid.y) - Math.round(y.mid.y) || x.mid.x - y.mid.x);

  return (
    <>
      <svg aria-hidden="true" className="pointer-events-none absolute inset-0 z-0 h-full w-full overflow-visible">
        {drawn.map(({ link, d, mid }, i) => {
          const key = link.kind === "key";
          const strong = active === link.dataset_id;
          return (
            <g key={i}>
              <path
                d={d}
                fill="none"
                stroke={key ? "var(--accent)" : "var(--map-link)"}
                strokeWidth={key ? (strong ? 2.5 : 2) : 1.5}
                strokeDasharray={key ? undefined : "4 4"}
                strokeLinecap="round"
              />
              {/* A wider, invisible stroke makes the line easy to click. */}
              <path
                d={d}
                fill="none"
                stroke="transparent"
                strokeWidth={12}
                className="cursor-pointer"
                style={{ pointerEvents: "stroke" }}
                onClick={() => onEdit(link.dataset_id, mid)}
              />
            </g>
          );
        })}
      </svg>
      {buttons.map(({ link, mid, label }, i) => (
        <button
          key={i}
          type="button"
          aria-label={label!}
          title={label!}
          data-link
          onClick={() => onEdit(link.dataset_id, mid)}
          className={`absolute z-[15] size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 transition-transform duration-100 hover:scale-125 ${
            link.kind === "key" ? "border-accent bg-surface" : "border-[var(--map-link)] bg-surface"
          } ${focusRing}`}
          style={{ left: mid.x, top: mid.y }}
        />
      ))}
    </>
  );
}
