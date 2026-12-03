# Generated Visuals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the app a generated identity (mark, welcome and empty-state art) and themed headline backdrops.

**Architecture:** Images are generated with Higgsfield, converted to WebP in `frontend/public/art/`, and referenced
by URL so they never enter the JS bundle. One `Art` component renders decorative images; backdrops are a CSS class
fed by a per-theme custom property.

**Tech Stack:** Higgsfield MCP (GPT Image 2.6, Recraft V4.1), React 19, Tailwind v4, vitest.

**Spec:** `docs/superpowers/specs/2026-12-03-higgsfield-visuals-design.md`

## Global Constraints

- Credit budget about 20 of 31.25; show the user mark options and main pieces before wiring them in.
- Each WebP ≤ 200 kB; nothing under `public/art` is imported from JS.
- Decorative only: `alt=""`, `aria-hidden`, no interaction depends on an image.
- Light and dark both work; text over a backdrop keeps its current contrast.
- No README edits on this branch (main has a newer README commit); the social preview goes in `docs/`.

## Review Focus

- Art fails to load (offline, 404): layout must not collapse or show a broken-image icon → fixed-size box, `onError` hides it.
- Theme switched while on the page: backdrop swaps with no reload (CSS variable, not JS).
- Phone width: welcome art and backdrop scale down, no horizontal scroll.
- Reduced motion: art never animates.
- Bundle check: `npm run size` stays under 350 kB and contains no image bytes.

---

### Task 1: Generate and convert the assets

**Files:** Create `frontend/public/art/{welcome,ask,board,hero-light,hero-dark}.webp`

- [ ] Generate: mark ×2 (Recraft vector), welcome (high, 2k, transparent), ask and board spots (medium, 1k, transparent), hero light and dark (high, 2k, 21:9).
- [ ] Show the user the options; pick.
- [ ] Download and convert to WebP; check each is ≤ 200 kB.

### Task 2: `Art` component

**Files:** Create `frontend/src/ui/Art.tsx`, `frontend/src/ui/Art.test.tsx`

**Interfaces:** Produces `Art({ name: "welcome" | "ask" | "board"; className?: string })`.

- [ ] Test `decorative image from public/art, lazy, hidden when it fails`: renders an `img` with `src="/art/welcome.webp"`, `alt=""`, `loading="lazy"`; after `fireEvent.error` it is no longer in the document.
- [ ] Implement; run `npx vitest run src/ui/Art.test.tsx`, expect PASS.

### Task 3: Place the art

**Files:** Modify `views/briefing/BriefingView.tsx` (`NoData`), `views/ask/AskView.tsx` (`Empty`), `views/board/BoardView.tsx` (`Empty`, replacing `BoardSketch`).

- [ ] Add `<Art>` above each heading at a fixed size; run the three views' tests, expect PASS.

### Task 4: Headline backdrop

**Files:** Modify `styles/tokens.css` (`--hero-art` in light, both dark blocks), `index.css` (`.hero-art`), `BriefingView.tsx` (`Hero` renders `<div aria-hidden className="hero-art" />`).

- [ ] `.hero-art`: absolute, `-z-20`, full-bleed width, faded with `mask-image` at sides and bottom.
- [ ] Check in the browser in both themes and at phone width.

### Task 5: New mark

**Files:** Modify `ui/BrandMark.tsx`, `public/favicon.svg`.

- [ ] Replace the paths with the chosen mark, simplified to read at 16 px; both files draw the same shape.

### Task 6: Social preview, checks, commit

**Files:** Create `docs/social-preview.png` (1280×640: dark hero art + an app screenshot).

- [ ] Compose locally (no credits).
- [ ] Run `npx tsc -b`, `npx vitest run`, `npm run build`, `npm run size`, `npm run lint`; rebuild Docker; look in the browser.
- [ ] Commit with explicit paths.
