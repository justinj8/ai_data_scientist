const MAX_HEADLINE = 160;
const NOT_A_HEADLINE = /^\s*(?:[-*+]\s|\d+[.)]\s|\||```|>)/;

/**
 * The agent starts every answer with a one-sentence bold headline on its own line. This splits it off:
 * the first non-empty line, without leading `#`s or surrounding `**`/`__`. There is no headline when the
 * text has only one line, or the line is longer than 160 characters or is a list, table, quote or code.
 */
export function splitHeadline(md: string): { headline: string | null; body: string } {
  const text = md.replace(/\r\n/g, "\n").trim();
  const lines = text.split("\n");
  const rest = lines.slice(1).join("\n").trim();
  const first = lines[0] ?? "";
  if (!rest || NOT_A_HEADLINE.test(first)) return { headline: null, body: text };
  let headline = first.trim().replace(/^#{1,6}\s+/, "");
  const wrapped = /^(\*\*|__)(.+)\1$/.exec(headline);
  if (wrapped) headline = wrapped[2];
  headline = headline.replace(/\*\*|__/g, "").trim();
  if (!headline || headline.length > MAX_HEADLINE) return { headline: null, body: text };
  return { headline, body: rest };
}

const LIST_ITEM = /^\s*(?:[-*+]|\d+[.)])\s+(.+)$/;
const FOLLOW_UP_INTRO = /follow|next|you (?:could|might|can) also|further|dig deeper|questions? to/i;
const MAX_FOLLOW_UPS = 5;

const cleanItem = (s: string) =>
  s
    .replace(/\*\*|__|\*|`/g, "")
    .trim()
    .replace(/^["“”']+|["“”']+$/g, "")
    .trim();

/**
 * Pulls the suggested follow-up questions out of an answer body: its last list, when the list ends the
 * text and either every item is a question or the line before it introduces follow-ups. The list and that
 * lead-in line leave the body.
 */
export function splitFollowUps(body: string): { body: string; followUps: string[] } {
  const lines = body.trimEnd().split("\n");
  const items: string[] = [];
  let j = lines.length - 1;
  while (j >= 0) {
    const m = LIST_ITEM.exec(lines[j]);
    if (!m) break;
    items.unshift(cleanItem(m[1]));
    j--;
  }
  if (items.length === 0 || items.length > MAX_FOLLOW_UPS) return { body, followUps: [] };
  if (items.some((q) => !q || q.length > MAX_HEADLINE)) return { body, followUps: [] };

  let k = j;
  while (k >= 0 && lines[k].trim() === "") k--;
  const lead = k >= 0 ? lines[k].trim() : "";
  const leadIsHeading = /^#{1,6}\s/.test(lead) || /^(\*\*|__).+(\*\*|__):?$/.test(lead) || lead.endsWith(":");
  const introduces = leadIsHeading && FOLLOW_UP_INTRO.test(lead);
  const questions = items.every((q) => q.endsWith("?"));
  if (!introduces && !questions) return { body, followUps: [] };

  const cut = introduces ? k : j + 1;
  return { body: lines.slice(0, cut).join("\n").trimEnd(), followUps: items };
}

/** 4.2 → "4.2s"; 72 → "1m 12s". */
export function formatDuration(s: number): string {
  if (s < 60) return `${s.toFixed(1)}s`;
  const m = Math.floor(s / 60);
  return `${m}m ${Math.round(s - m * 60)}s`;
}
