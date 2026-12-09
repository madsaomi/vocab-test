---
name: anti-slop-design
description: Design and refine Stanford Vocabulary UI screens without AI-slop patterns. Enforces the project's "Dictionary and notebook" design system (warm paper, navy ink, amber focus, Literata display + sans), clear visual hierarchy, restraint, and browser before/after verification. Use whenever designing, redesigning, or polishing any UI page or component in this repo.
---

# Anti-Slop Design System — Stanford Vocabulary

## 1. Visual Identity ("Dictionary and notebook")
Never replace or dilute the existing theme in `src/app/globals.css`:
- **Surfaces**: Warm paper (`--background`), crisp card paper (`--card`), subtle warm muted (`--muted`). Glass (`.glass`, `.action-dock`) is reserved strictly for floating chrome, never for content cards.
- **Ink & Accents**: Navy ink (`--primary` / `--foreground`), warm amber (`--ring` / `--accent`), semantic `--success`, `--warning`, `--destructive`. Never introduce raw hex/oklch values, purple/neon gradients, or foreign palettes.
- **Typography**: `font-display` (Literata serif) for dates, headings, key counts, and editorial focal points; `font-sans` for body copy, controls, and metadata; `tabular-nums` for all counters, dates, and percentages.
- **Components**: Compose from existing `src/components/ui/*` (`buttonVariants`, `Button`, etc.) and `src/components/app/page.tsx` (`Page`, `PageHeader`, `SectionTitle`, `StatusText`, `Notice`). Never add new icon packs, UI libraries, or one-off button styles.

## 2. Hard Anti-Slop Rules
Before shipping any screen or component, eliminate every one of these habits:
1. **No empty-state bloat**: Never let an empty/zero-data card dominate half the viewport with decorative height. Compact empty states so active queues and next actions stay visible without scrolling.
2. **No redundant subtitles or filler copy**: Never repeat a heading in a subtitle below it, and never add motivational fluff when the status is already clear.
3. **No card-inside-card or unnecessary chrome**: Use borders, spacing, hairline dividers (`divide-y`), and typographic hierarchy instead of wrapping every sub-item in its own card or pill badge.
4. **No decorative icons or emoji on every label**: Only use an icon when it speeds up scanning a control or state (e.g., navigation chevron, audio play, key action).
5. **No fake progress or ungrounded metrics**: Keep all counts and denominators real (`correct из total`, `SPEC §1, §7, §9`). Never show decorative sparklines, fake streaks, or empty rings taking huge space when there is no data yet.
6. **One clear focal action**: On any screen, the primary next step must visually lead. Secondary states (zero due, zero debt, no data yet) recede quietly instead of competing with equal visual weight.
7. **Consistent alignment & spacing grid**: Align elements to existing container edges and spacing steps (`gap-3`, `gap-4`, `p-5`, `sm:p-6`, `rounded-2xl`/`rounded-3xl`). Never invent arbitrary pixel offsets.

## 3. Redesign Workflow
1. **Inspect current state**: Read the screen's TSX and capture or inspect the live rendered page at desktop and narrow viewports.
2. **Audit the user job**: Identify who arrives, what they need to do first, and what blocks or dilutes that path (especially in both empty/initial states and populated/active states).
3. **Apply minimal structural moves**:
   - Rearrange hierarchy and proportions before restyling.
   - Keep all existing routes, data contracts, accessibility attributes (`aria-labelledby`, `sr-only`, `time dateTime`, focus rings), and Russian domain copy accurate.
4. **Verify**:
   - Run `npm run typecheck` and `npm test` (avoid `npm run build` if `npm run dev` is running on `.next`).
   - Visually inspect the updated screen in the browser and confirm zero console/runtime errors and clean layout at desktop & mobile widths.
