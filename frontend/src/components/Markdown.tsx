import { memo, useMemo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

const CITE_HREF = "#cite-";
const LABEL = String.raw`(?:S|R|H\d+\.)\d+`;
const CITATION = new RegExp(String.raw`\[(${LABEL}(?:\s*[,;]\s*${LABEL})*)\](?!\()`, "g");

/**
 * Investigate reports cite the steps behind a claim as `[H2.3]` (hypothesis 2's third step), `[S1]` (scoping) or
 * `[R1]` (a report check), alone or in lists like `[H1.2, S1]`. This turns each into a Markdown link that
 * `Markdown` renders as a citation chip.
 */
export function linkCitations(text: string): string {
  return text.replace(CITATION, (_, list: string) =>
    list
      .split(/\s*[,;]\s*/)
      .map((label) => `[${label}](${CITE_HREF}${label})`)
      .join(" "),
  );
}

/** Rendered markdown. Memoized: re-parsing every earlier answer on each streamed token made long threads lag.
 *  With `onCite`, citation links (see `linkCitations`) become chips that call it with their step label. */
export const Markdown = memo(function Markdown({ text, onCite }: { text: string; onCite?: (label: string) => void }) {
  const components = useMemo<Components | undefined>(
    () =>
      onCite && {
        a: ({ href, children, node: _node, ...rest }) => {
          if (href?.startsWith(CITE_HREF)) {
            const label = href.slice(CITE_HREF.length);
            return (
              <a
                href={href}
                onClick={(e) => {
                  e.preventDefault();
                  onCite(label);
                }}
                className="cite"
                aria-label={`Show step ${label}`}
              >
                {children}
              </a>
            );
          }
          return (
            <a href={href} {...rest}>
              {children}
            </a>
          );
        },
      },
    [onCite],
  );
  return (
    <div className="prose-answer max-w-[72ch]">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {text}
      </ReactMarkdown>
    </div>
  );
});
