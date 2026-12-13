---
name: kubespot-ui
description: Use before writing or changing any KubeSpot frontend (React, TypeScript, Tailwind). Defines the visual language, tokens, layout and review checklist so the UI looks like a real engineering operations console, not a generic AI-generated page.
---

# KubeSpot UI skill

Goal: the dashboard should look like a tool built by a careful engineering team (think Grafana, Linear, Vercel dashboard): calm, dense, readable, trustworthy. It is an **operations console**, not a landing page.

## Process (always)
1. Read this file. Check `src/styles/tokens.css` exists; if not, create it from the tokens below and use only those tokens.
2. Build with **real data and real states**. No lorem ipsum, no fake numbers, no placeholder charts.
3. After each page, open it in the browser, take a screenshot at 1440x900 and 1280x720, and go through the checklist at the end. Fix issues before moving on.

## Do not do (these make a UI look AI-generated)
- No purple/pink/blue gradients, glowing shadows, glassmorphism, neon, or animated backgrounds.
- No emoji as icons or as decoration. Use `lucide-react` icons, one stroke width (1.5), sized 16 or 20.
- No big hero sections, taglines, "Welcome back!" banners, or marketing copy inside the app.
- No cards inside cards inside cards. No giant rounded corners (max 8px). No shadow on everything.
- No rainbow charts or 3D. No sparkle or "AI magic" icons; the assistant is just "Policy Assistant".
- No centred paragraphs, no all-caps headings, no Title Case On Every Label (use sentence case).
- No decorative stat tiles that repeat the same number as a chart below.
- No vague copy ("Unlock insights"). Be specific ("3 nodes, 28 pods, last updated 4 s ago").

## Visual language
- **Light theme default**, optional dark theme through the same tokens (`[data-theme="dark"]`).
- **One accent colour** (blue) plus neutral greys. Status colours are only for status: green ok, amber warning, red error, grey unknown. Never use status colours for decoration.
- **Flat surfaces**: 1px borders, almost no shadows (only on popovers and modals). Radius 6px for controls and 8px for panels.
- **Dense but breathable**: table rows 36 to 40px, panel padding 16px, page padding 24px.
- **Table-first**. Data is shown in tables, small charts and timelines. Use cards only to group a panel with a title.

## Tokens (`src/styles/tokens.css`)
```css
:root{
  --font-sans: "Inter", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, Menlo, Consolas, monospace;

  --bg: #F7F8FA;        --surface: #FFFFFF;   --surface-2: #F1F3F6;
  --border: #E3E7ED;    --border-strong: #CBD2DC;
  --text: #111827;      --text-2: #4B5563;    --text-3: #6B7280;

  --accent: #1F5FBF;    --accent-hover: #194E9C;  --accent-soft: #E8F0FB;
  --ok: #1E8E5A;  --ok-soft: #E4F5EC;
  --warn: #B7791F; --warn-soft: #FDF3E1;
  --err: #C23A3A;  --err-soft: #FBE9E9;
  --unknown: #6B7280; --unknown-soft: #EEF0F3;

  --radius-sm: 6px; --radius-md: 8px;
  --space-1: 4px; --space-2: 8px; --space-3: 12px; --space-4: 16px; --space-6: 24px; --space-8: 32px;
}
[data-theme="dark"]{
  --bg:#0F141B; --surface:#161C25; --surface-2:#1C2430; --border:#273142; --border-strong:#364359;
  --text:#E6EAF0; --text-2:#AAB4C3; --text-3:#8893A4;
  --accent:#5B9BF0; --accent-hover:#7DB0F5; --accent-soft:#16253B;
}
```
Use spacing only from the scale (4, 8, 12, 16, 24, 32). Do not invent new colours; add a token first if one is truly needed.

## Typography
- Inter (or the system stack). Sizes: 12 (meta), 13 (table), 14 (body), 16 (panel title), 20 (page title). Max two weights: 400 and 600.
- **Numbers use `font-variant-numeric: tabular-nums`** so columns line up. IDs, pod names, node names and metric values in the mono font.
- Line height 1.4 to 1.5. Left-aligned text; numeric columns right-aligned.

## Layout (single page)
- The app is **one page, no router, no sidebar**. Slim top bar (product name, cluster name, module health dots, Live indicator with last-updated time), then stacked sections in this order: demo strip, nodes and forecast, decisions and reclamation, assistant, comparison, audit tail.
- Content max width 1440px, 12-column grid, gap 16px. Two panels per row from 1024px up; stack below 1024px and let tables scroll horizontally. Primary target 1280 to 1920px.
- Each section has a small title and one-line description. Put the most important panel top-left. Details open in a right-side drawer, not a new page.
- The demo strip is the only prominent element: a 4-step stepper, one primary "Run demo" button, a secondary "Reset", and one plain sentence describing the current step.

## Components
- **Tables:** sticky header, hover row, sortable columns where useful, monospace for identifiers, truncate with tooltip, relative time with absolute time in tooltip ("4 s ago").
- **Status badges:** small pill with a dot and text (never colour alone). Examples: `Running`, `Pending`, `Rejected`, `ml`, `fallback`, `synthetic`, `simulated`.
- **Charts (Recharts):** light grid lines (horizontal only), no legend box when there are 1 or 2 series (label directly), predicted = dashed accent line, actual = solid dark line, axis units always shown, tooltip with exact values, no animation on live-updating charts.
- **Forms and buttons:** one primary button per view; secondary are outlined; destructive actions use red and ask for confirmation. Visible focus ring (2px accent).
- **Empty states:** a short sentence and what to do ("No decisions yet. Deploy a pod with schedulerName kubespot."). **Loading:** skeleton rows, not spinners over blank pages. **Errors:** inline message with the reason and a retry button.
- **Live data:** show a small "Live" indicator and last-updated time; when the stream drops, show "Disconnected, retrying" instead of silently showing stale data.
- **Honesty labels:** anything synthetic or simulated carries a visible badge and a tooltip explaining why (for example Node Lab: "Simulated capacity. kind cannot add real nodes.").

## Copy
- Plain, specific, sentence case. Say what happened and why ("Placed on worker-2: highest score (194.9), 41% CPU spare in 5 min").
- Units always shown (%, m, Mi, ms). Round sensibly (1 decimal for percentages, 0 for counts).
- Never show raw JSON or stack traces to the user; offer a "Copy details" action instead.

## Accessibility and quality
- Text contrast at least WCAG AA. Never rely on colour alone. Everything reachable by keyboard; semantic HTML (`table`, `button`, `nav`, `main`). `aria-label` on icon-only buttons.
- No layout shift on data refresh. No console errors or warnings.

## Review checklist (run on every screenshot)
- [ ] Looks like an ops tool: no hero, no gradients, no emoji, no decorative cards.
- [ ] Only token colours and spacing-scale values used.
- [ ] Numbers are tabular and aligned; identifiers are monospace.
- [ ] Real data shown; synthetic/simulated items labelled.
- [ ] Loading, empty and error states exist and look intentional.
- [ ] Charts are minimal, labelled with units, no animation on live data.
- [ ] Keyboard focus visible; contrast passes; works at 1280 px.
- [ ] Copy is specific and in sentence case.
