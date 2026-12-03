/** The app's mark: a line of measurements rising to a finding, on the accent gradient. Matches public/favicon.svg. */
const NODES = [
  [7, 21.7],
  [13.6, 13.6],
  [17.3, 18.2],
] as const;

export function BrandMark({ size = 20 }: { size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 32 32" className="shrink-0">
      <defs>
        <linearGradient id="brand-mark-fill" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#02abff" />
          <stop offset="1" stopColor="#9824ff" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="7.5" fill="url(#brand-mark-fill)" />
      <path d="M7 21.7 13.6 13.6 17.3 18.2 24.3 11" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
      {NODES.map(([cx, cy]) => (
        <g key={cx}>
          <circle cx={cx} cy={cy} r="2.4" fill="#fff" />
          <circle cx={cx} cy={cy} r="1.1" fill="#4f68fe" />
        </g>
      ))}
      <circle cx="24.3" cy="11" r="3.1" fill="#fff" />
    </svg>
  );
}
