import { CircleAlert, Copy, Download, ImageDown, Pin, Sigma } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";
import type { ReactNode } from "react";
import type { ChartBlock, TableBlock, UIBlock } from "../api/types";
import { downloadCsv, fileStem, toTsv } from "./csv";
import { DataTable } from "./DataTable";
import { Markdown } from "./Markdown";
import { downloadChartPng, PlotlyChart } from "./PlotlyChart";

type Props = { block: UIBlock; onPin?: (block: UIBlock) => void; compact?: boolean };

// The quiet text buttons under a block: Pin to board, Copy, Download CSV.
const ACTION =
  "inline-flex items-center gap-1 rounded-[6px] px-1.5 py-0.5 text-[12px] leading-4 text-tertiary transition-colors duration-150 hover:bg-fill hover:text-accent";

async function copyTable(columns: string[], rows: unknown[][]) {
  try {
    await navigator.clipboard.writeText(toTsv(columns, rows));
    toast(`Copied ${rows.length.toLocaleString()} ${rows.length === 1 ? "row" : "rows"}`, { description: "Paste into a spreadsheet." });
  } catch {
    toast.error("Couldn't copy the table.");
  }
}

/** Renders one tool output block (table, chart, metrics, text, image or error) in the app's glass: a chart or
 *  picture on an inner pane, figures in the display face, an error as a calm note with its traceback folded. */
export function BlockView({ block, onPin, compact }: Props) {
  const pin = onPin && (block.type === "table" || block.type === "chart" || block.type === "metrics") && (
    <button type="button" onClick={() => onPin(block)} className={ACTION}>
      <Pin size={12} aria-hidden="true" /> Pin to board
    </button>
  );
  switch (block.type) {
    case "table":
      return <TableBlockView block={block} compact={compact} pin={pin} />;
    case "chart":
      return <ChartBlockView figure={block.figure} title={block.title} height={compact ? 240 : 320} pin={pin} />;
    case "metrics":
      return (
        <div>
          <dl className="m-0 grid grid-cols-[repeat(auto-fill,minmax(132px,1fr))] gap-px overflow-hidden rounded-card bg-separator hairline">
            {block.items.map((m, i) => (
              <div key={`${m.label}-${i}`} className="min-w-0 bg-surface px-3.5 py-2.5">
                <dt className="truncate text-[12px] leading-4 text-tertiary" title={m.label}>
                  {m.label}
                </dt>
                <dd className="t-figure m-0 mt-0.5 text-[19px] leading-6 break-words text-label">{m.value}</dd>
                {m.detail && <dd className="m-0 mt-0.5 text-[12px] leading-4 text-secondary">{m.detail}</dd>}
              </div>
            ))}
          </dl>
          {pin && <div className="mt-0.5 -ml-1.5">{pin}</div>}
        </div>
      );
    case "text":
      return block.format === "markdown" ? (
        <div className="text-[14px] leading-[20px] text-label [&_.prose-answer>:first-child]:mt-0">
          <Markdown text={block.text} />
        </div>
      ) : (
        <pre className="hairline m-0 max-h-64 overflow-auto rounded-control bg-surface px-3 py-2 font-mono text-[12.5px] leading-[18px] whitespace-pre-wrap text-label">
          {block.text}
        </pre>
      );
    case "image":
      return (
        <div className="hairline overflow-hidden rounded-card bg-white p-2">
          <img src={`data:image/png;base64,${block.png_b64}`} alt="Chart from Python code" className="mx-auto block max-w-full" />
        </div>
      );
    case "error":
      return (
        <div role="note" className="flex gap-2.5 rounded-control bg-[color-mix(in_srgb,var(--red)_9%,transparent)] px-3 py-2.5 text-[13px] leading-[18px]">
          <CircleAlert size={14} strokeWidth={1.75} aria-hidden="true" className="mt-0.5 shrink-0 text-red" />
          <div className="min-w-0 flex-1">
            <p className="m-0 font-medium break-words text-label">{block.message}</p>
            {block.detail && (
              <details className="mt-1 group/tb">
                <summary className="cursor-pointer text-[12px] text-secondary select-none hover:text-label">Show the traceback</summary>
                <pre className="mt-1.5 max-h-56 overflow-auto font-mono text-[11.5px] leading-[16px] whitespace-pre-wrap text-secondary">{block.detail}</pre>
              </details>
            )}
          </div>
        </div>
      );
  }
}

function ChartBlockView({ figure, title, height, pin }: { figure: ChartBlock["figure"]; title?: string | null; height: number; pin: ReactNode }) {
  const frame = useRef<HTMLDivElement>(null);
  return (
    <figure className="m-0">
      <div ref={frame} className="hairline rounded-card bg-surface px-3 py-2.5">
        <PlotlyChart figure={figure} height={height} />
      </div>
      {title && <figcaption className="sr-only">{title}</figcaption>}
      <div className="mt-0.5 -ml-1.5 flex flex-wrap gap-1">
        {pin}
        <button type="button" onClick={() => frame.current && void downloadChartPng(frame.current, fileStem(title, "chart"))} className={ACTION}>
          <ImageDown size={12} aria-hidden="true" /> Save image
        </button>
      </div>
    </figure>
  );
}

function TableBlockView({ block, compact, pin }: { block: TableBlock; compact?: boolean; pin: ReactNode }) {
  const [summary, setSummary] = useState(false);
  const partial = block.total_rows > block.rows.length ? `The ${block.rows.length.toLocaleString()} rows shown` : undefined;
  const numeric = block.rows.length > 1 && block.columns.some((_, i) => block.rows.some((r) => typeof r[i] === "number"));
  return (
    <div>
      <DataTable block={block} maxHeight={compact ? 220 : 320} summary={summary} />
      <div className="mt-0.5 -ml-1.5 flex flex-wrap gap-1">
        {pin}
        {numeric && (
          <button type="button" aria-pressed={summary} onClick={() => setSummary((v) => !v)} className={`${ACTION} ${summary ? "text-accent" : ""}`}>
            <Sigma size={12} aria-hidden="true" /> {summary ? "Hide summary" : "Summary"}
          </button>
        )}
        <button type="button" onClick={() => void copyTable(block.columns, block.rows)} title={partial} className={ACTION}>
          <Copy size={12} aria-hidden="true" /> Copy
        </button>
        <button type="button" onClick={() => downloadCsv(block.columns, block.rows)} title={partial} className={ACTION}>
          <Download size={12} aria-hidden="true" /> Download CSV
        </button>
      </div>
    </div>
  );
}
