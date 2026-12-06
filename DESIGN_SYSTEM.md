# EvalGate Design System — Design A (Apple Light)

**Aesthetic Direction:** Apple Light (`tA`) — quiet, crisp, editorial developer workspace.
All four routes (`/`, `/runs/[id]`, `/suites`, `/policies`) share a unified `#fbfbfd` canvas, floating `#ffffff` cards (`18px` radius, `1px solid #e8e8ed`, subtle ambient `--sh` shadow), bold `44px` display headers, `.seg` pill segmented controls, borderless soft-tinted `<code>` chips, and calm CI status pills.

---

## 1. Visual Principles & Guardrails

### Core Principles
1. **Apple Light Surface Hierarchy:** `#fbfbfd` (`--bg`) page canvas with `#ffffff` (`--cd`) elevated cards separated by `1px solid #e8e8ed` (`--ln`) hairlines and `--sh` ambient elevation.
2. **Centered Editorial Container (`.wrap`):** Every route renders inside `.wrap` (`max-width: 1360px; margin: 0 auto; padding: 36px 32px;`) beneath a sticky frosted translucent top bar (`.top`).
3. **Strict Typographic Split:** Body copy (`14px / 1.45`), display headings (`44px` `h1`, `25px` `h2`, `800` `-0.03em`), and all table/KPI numbers render strictly in sans-serif (`-apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", sans-serif`). Monospace (`12px ui-monospace, "SF Mono", Menlo, monospace`) is reserved strictly for `code` chips (branches, SHAs, case IDs, schemas, diffs, YAML).
4. **Semantic Restraint:** Color appears *only* in borderless status `.pill` badges, `.chip` violation tags, numeric deltas, and `.st` barcode bars. Focus rings and selected rows use subtle `#0071e3` (`--acc`).

### Strict "Do Not Add" Guardrails
- NO heavy dark/black hero banners (including modal headers)
- NO purple/blue gradients, neon glows, sparkle/robot AI icons, rainbow charts, 4-card icon-badge grids, or "Upgrade to Pro" banners
- NO uppercase table headers or inline micro-barcodes inside Runs list rows
- NO nested boxes inside boxes inside right inspectors (only the single clean `.stats` strip has an inner `1px` border)
- NO hard bordered rectangles around branch names, SHAs, or metadata (`code` chips are borderless soft tints)
- NO raw unstyled native `<select>` dropdowns

---

## 2. Exact CSS Tokens (`tA`)

```css
:root {
  --bg: #fbfbfd;
  --cd: #ffffff;
  --ink: #1d1d1f;
  --mut: #86868b;
  --ln: #e8e8ed;
  --acc: #0071e3;
  --ok: #1f8a3b;
  --okb: #e8f6ec;
  --bad: #d70015;
  --badb: #fdecee;
  --wn: #b25e00;
  --wnb: #fff3e0;
  --r: 18px;
  --sh: 0 1px 2px rgba(0, 0, 0, .04), 0 8px 30px rgba(0, 0, 0, .04);
}
```

### Radii & Elevation
- **Primary `.card`:** `border-radius: 18px` (`--r`), `border: 1px solid var(--ln)`, `box-shadow: var(--sh)`
- **Inner `.stats` strip:** `border-radius: 14px`, `border: 1px solid var(--ln)`
- **Pills, buttons, inputs, `.seg` controls, active nav links:** `border-radius: 99px`
- **Inline `<code>` chips:** `border-radius: 6px`, borderless `background: color-mix(in srgb, var(--mut) 15%, transparent)`
- **Slide-over drawer (`.dr-panel`):** `border-radius: 24px 0 0 24px`, `box-shadow: -24px 0 60px rgba(20, 24, 40, .14)`
- **Active `.seg button.on` thumb:** `box-shadow: 0 1px 3px rgba(0, 0, 0, .14)`

---

## 3. Typography

- **Body:** `14px / 1.45`, `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", "Segoe UI", sans-serif`, `-webkit-font-smoothing: antialiased`
- **Headings (`h1`, `h2`, `.hd`):** `-apple-system, "SF Pro Display", "Inter", sans-serif`, `font-weight: 800`, `letter-spacing: -0.03em`
- **Page `h1`:** `44px`, `line-height: 1.05` (`34px` below `1000px`)
- **Inspector `h2`:** `25px`, `line-height: 1.15`
- **Code / Branch / SHA / Case ID (`code`):** `12px ui-monospace, "SF Mono", Menlo, monospace`, `padding: 2px 7px`, `border-radius: 6px`, borderless
- **Table & Stat Numbers:** Strictly sans-serif (`font-weight: 700` in rows; `21px`, `font-weight: 800`, `letter-spacing: -0.03em` in `.stats`)

---

## 4. Shared Primitives

- **Status Pill (`.pill`):** `font-size: 11px; font-weight: 700; letter-spacing: 0.04em; padding: 3px 10px; border-radius: 99px; display: inline-flex; gap: 5px; align-items: center; white-space: nowrap;` with a `6px × 6px` `border-radius: 50%` `currentColor` leading dot and borderless soft tint (`--okb`, `--badb`, `--wnb`).
- **Primary CTA (`.cta`):** `background: var(--ink); color: var(--bg); padding: 10px 18px; border-radius: 99px; font-weight: 600;` (zero border, zero gradient).
- **Card (`.card`):** `background: var(--cd); border: 1px solid var(--ln); border-radius: var(--r); box-shadow: var(--sh);`.
- **Segmented Control (`.seg`):** `display: inline-flex; background: color-mix(in srgb, var(--mut) 14%, transparent); border-radius: 99px; padding: 3px;`. Buttons: `padding: 6px 14px; border-radius: 99px; font-weight: 500; color: var(--mut);`. Active `.on`: `background: var(--cd); color: var(--ink); box-shadow: 0 1px 3px rgba(0, 0, 0, .14);`.
- **Focus Ring:** `outline: 2px solid var(--acc); outline-offset: 2px;` on `:focus-visible`.

---

## 5. Shell & Route Architecture

### Sticky Top Bar (`.top`, `AppShell.tsx`)
- `position: sticky; top: 0; z-index: 50; backdrop-filter: blur(18px); background: color-mix(in srgb, var(--bg) 85%, transparent); border-bottom: 1px solid var(--ln); padding: 14px 32px; display: flex; align-items: center; gap: 18px;`
- Left to right: `.logo` (`EvalGate`, `17px`, `800`, `-0.02em`) → muted `/` + bold `acme/codebase-ai` → `.pill.PASS` (`main@a81c4f2`) → `.nav` pills (`Runs`, `Diff Inspector`, `Test Suites`, `Gate Policy`, active gets `--ink` bg / `--bg` text) → flex spacer → `.cta` (`Run eval`).
- `⌘K` Quick Jump Command Palette remains active via keyboard shortcut without cluttering the header.

### 1. Runs (`/`, `RunsExplorer.tsx`)
- `.wrap` with `44px` `<h1>Runs</h1>` + `17px` muted subtitle.
- `.bar` with `.seg` (`All 10`, `PRs 6`, `main 3`, `Failed 2`) + pill `<input placeholder="Filter PR, branch, SHA" />`.
- `.split` (`minmax(0, 1fr) 410px`, `gap: 24px`):
  - Left `.card.list`: 7-column airy `.row` items (`minmax(0, 2.4fr) minmax(0, 1.3fr) 78px 84px 84px 92px 54px`), hover `7%` muted tint, selected `8%` `--acc` tint, zero uppercase headers, zero inline row barcodes.
  - Right sticky `.card.side2` (`padding: 26px; top: 76px`): `.dh` header, `25px` `h2`, borderless `<code>` branch/SHA chips, `.chips`, full-width `.cta` (`Open side-by-side diff`), 3-column `.stats` strip, `25 cases` `.st` barcode (`height: 34px`, `55%` pass / `100%` fail / `--ln` pending), and `Top regressions` `.rg` list.

### 2. Diff Inspector (`/runs/[id]`, `RunDiffInspector.tsx`)
- `.wrap` with back-to-runs link, `44px` `<h1>` + verdict `.pill` + `17px` subtitle, inline metadata & telemetry, interactive `.st` barcode, `.bar` with `.seg` filter (`All`, `Regressed`, `Improved`, `Failed`), pill search, `Line Diff` / `Clean Output` `.seg`, and case stepper.
- Split layout of floating `.card` case selector rail + floating `.card` synchronized side-by-side Baseline (`main`) vs. Candidate diff viewer (`j`/`k` navigation and `?case=` deep links preserved).

### 3. Test Suites (`/suites`, `SuitesManager.tsx`)
- `.wrap` with `44px` `<h1>Test Suites</h1>` + `17px` subtitle, `.seg` version switcher (`v2.4`, `v2.3`, `v2.2`), category `.seg`, pill search, secondary pill `Import JSONL`, and `.cta` `Add test case`.
- Split layout of floating `.card` case list on the left + sticky floating `.card` schema/rubric detail on the right + Apple-style slide-over drawer (`border-radius: 24px 0 0 24px; box-shadow: -24px 0 60px rgba(20, 24, 40, .14)`).

### 4. Gate Policy (`/policies`, `PolicyConfigurator.tsx`)
- `.wrap` with `44px` `<h1>Gate Policy</h1>` + `17px` subtitle + `Reset Defaults` & `.cta` `Save Policy` buttons.
- Two-column split of floating `.card` Apple-Settings-style grouped policy controls on the left + sticky floating `.card` live `Rendered` / `Markdown` GitHub PR report preview on the right.
