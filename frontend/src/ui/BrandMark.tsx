/** The app's mark: a rising line of measurements on the accent gradient. Matches public/favicon.svg. */
export function BrandMark({ size = 20 }: { size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 32 32" className="shrink-0">
      <defs>
        <linearGradient id="brand-mark-fill" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#2b8cff" />
          <stop offset="1" stopColor="#5e5ce6" />
        </linearGradient>
      </defs>
      <rect width="32" height="32" rx="8" fill="url(#brand-mark-fill)" />
      <path d="M7.5 21.5 12.5 15.5 17 18.5 24.5 9.5" fill="none" stroke="#fff" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="24.5" cy="9.5" r="2.5" fill="#fff" />
      <circle cx="7.5" cy="21.5" r="1.6" fill="#fff" fillOpacity="0.7" />
    </svg>
  );
}
