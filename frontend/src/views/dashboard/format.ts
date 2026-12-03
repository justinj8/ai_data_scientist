import type { DashAgg, DashFormat, DashGrain } from "../../api/types";

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumSignificantDigits: 3 });
const whole = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const cents = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const short = new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 });
const MINUS = "−";

/** A number as the dashboard shows it: compact past four digits, money with a $, rates as percents. */
export function formatValue(v: number | null | undefined, format: DashFormat): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const sign = v < 0 ? MINUS : "";
  const a = Math.abs(v);
  switch (format) {
    case "count":
      return sign + (a < 10_000 ? whole.format(a) : compact.format(a));
    case "money":
      return `${sign}$${a < 1_000 ? (Number.isInteger(a) ? whole.format(a) : cents.format(a)) : compact.format(a)}`;
    case "percent":
      return `${sign}${short.format(a * 100)}%`;
    default:
      return sign + (a < 10_000 ? short.format(a) : compact.format(a));
  }
}

/** A full value for tooltips: every digit, money to the cent. */
export function formatExact(v: number | null | undefined, format: DashFormat): string {
  if (v == null || !Number.isFinite(v)) return "—";
  if (format === "percent") return `${short.format(v * 100)}%`;
  if (format === "money") return `${v < 0 ? MINUS : ""}$${cents.format(Math.abs(v))}`;
  if (format === "count") return whole.format(v);
  return short.format(v);
}

/** "+4.2%", "−3.1%". */
export function formatDelta(d: number): string {
  const pct = Math.abs(d * 100);
  const text = pct >= 100 ? whole.format(pct) : short.format(Number(pct.toFixed(1)));
  return `${d > 0 ? "+" : d < 0 ? MINUS : ""}${text}%`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** A period's start date (YYYY-MM-DD) as a label for its grain: "Jun 2024", "Q2 2024", "Week of Jun 3, 2024". */
export function formatPeriod(iso: string, grain: DashGrain | null): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  if (!y || !m) return iso;
  const day = `${MONTHS[m - 1]} ${d}, ${y}`;
  switch (grain) {
    case "year":
      return String(y);
    case "quarter":
      return `Q${Math.floor((m - 1) / 3) + 1} ${y}`;
    case "month":
      return `${MONTHS[m - 1]} ${y}`;
    case "week":
      return `Week of ${day}`;
    default:
      return day;
  }
}

/** "order_date" -> "order date". */
export function human(column: string): string {
  return column.replace(/[_\s]+/g, " ").trim();
}

export function capitalize(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** What a chart measures: "Total revenue", "Average units", "Rows". */
export function measureLabel(measure: string | null, agg: DashAgg): string {
  if (agg === "count" || !measure) return "Rows";
  return `${agg === "sum" ? "Total" : "Average"} ${human(measure)}`;
}

/** The d3 tick format for an axis showing values of ``format``. */
export function tickFormat(format: DashFormat): { tickformat: string; tickprefix?: string } {
  if (format === "percent") return { tickformat: ".0%" };
  if (format === "money") return { tickformat: "~s", tickprefix: "$" };
  return { tickformat: "~s" };
}
