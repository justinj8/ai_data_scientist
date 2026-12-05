import type { ReactNode } from "react";

/** The Briefing's centred column. */
export function Page({ children }: { children: ReactNode }) {
  return <div className="mx-auto flex max-w-[860px] flex-col items-stretch pt-[30px] pb-6 text-center">{children}</div>;
}

/** A caption, the display headline and a subtitle; `after` sits under the text (the headline's trend). */
export function Hero({ caption, title, subtitle, after }: { caption?: ReactNode; title: string; subtitle?: string; after?: ReactNode }) {
  return (
    <header className="flex flex-col items-center px-2">
      {caption}
      <h1 className="mx-auto mt-[14px] mb-[6px] max-w-[820px] t-display text-[clamp(34px,7.5vw,58px)] leading-[1.04] tracking-[-0.038em] text-balance text-label">
        {title}
      </h1>
      {subtitle && <p className="mx-auto max-w-[620px] text-[17px] leading-[22px] text-pretty text-secondary">{subtitle}</p>}
      {after}
    </header>
  );
}
