# Generated visuals: identity, welcome and backdrops

**Why:** the app is a portfolio piece. Today its brand mark is a hand-drawn SVG, the welcome screen before any data
is added is a line of text, the Ask and Board empty states are plain, and the hero sits on a CSS glow. Recruiters
judge it at a glance, so these first-impression surfaces should look deliberate and specific to a data tool.

## Approaches

- **A. Identity and first impression:** new vector mark, a welcome illustration, empty-state spots, a
  README/social preview. Chosen.
- **B. Showcase pieces only** (README hero, social card, animated loop): helps the repo page, barely changes the
  app. Not chosen.
- **C. Atmosphere:** generated backdrops behind the headline and canvas. Chosen together with A.

## Goals

- One visual language across every generated piece: frosted-glass forms lit in the existing accent
  (#2b8cff → #5e5ce6), soft studio light, measurements as points and rising lines. Made for this app, not stock.
- Works in light and dark: objects on transparent backgrounds; backdrops get one version per theme.
- Text stays readable: backdrops sit behind content, masked and faded, never under body copy at full strength.

## Non-goals and anti-goals

- No people, no robots, no "AI brain" imagery, no generated text inside images.
- No change to charts or data views beyond what sits behind the Briefing headline.
- Fails if it looks like a stock SaaS landing page, slows the first paint, or bloats the JS bundle.

## Assets (Higgsfield, ~31 credits available, budget ~20)

| Asset | Model | Where | Est. credits |
|---|---|---|---|
| App mark, 2 options | Recraft V4.1 vector | `ui/BrandMark.tsx`, `public/favicon.svg` | 5 |
| Welcome illustration (glass rising line on points) | GPT Image 2.6, high, 2k, transparent | Briefing "Add data" state | 2–4 |
| Ask empty spot (glass bubble holding a small chart) | GPT Image 2.6, medium, 1k, transparent | Ask empty state | 1 |
| Board empty spot (glass cards pinned) | GPT Image 2.6, medium, 1k, transparent | Board empty state | 1 |
| Hero backdrop, light + dark (flowing light ribbons, data streams) | GPT Image 2.6, high, 2k, 21:9 | Briefing header, top of canvas | 4 |
| README / social preview | composed locally: dark backdrop + a real app screenshot | `docs/`, README | 0 |

## Build notes

- Images go in `frontend/public/art/` as WebP (target ≤ 200 kB each), referenced by URL so they stay out of the
  JS bundle; empty-state images lazy-load.
- Theme swap through CSS custom properties (`--hero-art`) set in the light and dark blocks of `tokens.css`.
- Backdrop: `mask-image` fades it at the edges and bottom; the existing hero trend line draws on top.
- Generated SVG mark is simplified by hand if needed so it reads at 16 px; the favicon and `BrandMark` stay identical.
- Every image gets empty `alt` (decorative) and nothing interactive depends on it.

## Left to the builder

Exact prompts, picking between generated options (shown to the user before wiring in), sizes and opacity.

## Revision after review (same day)

The user found the glossy glass illustrations and particle ribbons too cartoony and asked for a minimal, Apple-like
look. Changes:

- Empty states use thin-line symbols drawn in code on the 24-unit SF Symbols grid (`ui/Glyph.tsx`): one 1.5 stroke,
  accent color, on a softly tinted rounded tile. The three generated illustrations are dropped.
- The headline backdrop is regenerated as a single silky fold of color (macOS-wallpaper style, no particles), shown
  blurred and faded so it reads as a glow under the content.
- The mark (redrawn by hand from the Recraft option) and the social preview stay; the preview uses the new backdrop.
