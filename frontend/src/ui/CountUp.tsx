import { parseFigure, useCountUp } from "./entrance";

/** Shows a figure such as "+6.9%" counting up to itself, keeping its sign, unit and decimals. Screen
 *  readers and text search get the final figure only. */
export function CountUp({ text, id }: { text: string; id: string }) {
  const fig = parseFigure(text);
  const v = useCountUp(fig?.value ?? 0, id);
  if (!fig) return <>{text}</>;
  const n = v.toLocaleString("en-US", {
    minimumFractionDigits: fig.decimals,
    maximumFractionDigits: fig.decimals,
    useGrouping: fig.grouped,
  });
  return (
    <>
      <span className="sr-only">{text}</span>
      <span aria-hidden="true">{`${fig.prefix}${n}${fig.suffix}`}</span>
    </>
  );
}
