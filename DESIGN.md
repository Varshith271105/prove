---
name: Prove
description: A light gallery for research papers, where white planes rest on a cool ground and the paper itself is the one 3D object.
colors:
  ultramarine: "#3346ff"
  ultramarine-deep: "#2232e6"
  ultramarine-wash: "#e9ecff"
  ultramarine-line: "#d2d8ff"
  ground: "#eceef2"
  ground-glow: "#f7f8fb"
  plane: "#ffffff"
  plane-2: "#f5f6f9"
  ink: "#0b0d12"
  ink-2: "#3b404b"
  ink-3: "#5f6573"
  ink-placeholder: "#737a88"
  line: "#dde0e7"
  line-2: "#c9cdd6"
  red: "#c8323a"
  red-wash: "#fdeaea"
  red-line: "#f4c9cb"
  amber: "#9a5c00"
  amber-fill: "#f2a81d"
  amber-wash: "#fdf2dc"
  green: "#15805a"
  green-wash: "#e1f4eb"
  green-line: "#bfe6d3"
  rail-text: "#c9ccd6"
  rail-muted: "#9399a8"
  rail-hover: "#171a22"
  rail-current: "#1b1f29"
  rail-rule: "#1d212b"
  rail-sheet: "#2d3240"
  rail-idle: "#4a5060"
  rail-green: "#3ccf8e"
  rail-ultramarine: "#7d8bff"
  rail-red: "#ff6b6b"
  shimmer-low: "#e2e5ec"
  shimmer-high: "#f3f4f8"
typography:
  code:
    fontFamily: "ui-monospace, Cascadia Code, SF Mono, Consolas, monospace"
    fontSize: "13.5px"
    fontWeight: 400
    lineHeight: 1.6
  display-xl:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "clamp(2.6rem, 1.4rem + 4.4vw, 5.2rem)"
    fontWeight: 650
    lineHeight: 0.98
    letterSpacing: "-0.035em"
  display:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "clamp(2.6rem, 1.4rem + 3.6vw, 4.6rem)"
    fontWeight: 650
    lineHeight: 1.02
    letterSpacing: "-0.035em"
  wordmark:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "3rem"
    fontWeight: 650
    lineHeight: 1
    letterSpacing: "-0.04em"
  headline:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "clamp(2rem, 1.2rem + 2.4vw, 3.4rem)"
    fontWeight: 650
    lineHeight: 1.02
    letterSpacing: "-0.035em"
  figure:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "2.6rem"
    fontWeight: 650
    lineHeight: 1
    letterSpacing: "-0.04em"
    fontFeature: "tnum"
  title-lg:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "-0.02em"
  title:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "1.28rem"
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "-0.02em"
  title-sm:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "1.2rem"
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "-0.02em"
  subtitle:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "1.08rem"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  heading-sm:
    fontFamily: "Bricolage Grotesque Variable, Geist Variable, system-ui, sans-serif"
    fontSize: "0.98rem"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "-0.02em"
  body-lg:
    fontFamily: "Geist Variable, system-ui, sans-serif"
    fontSize: "1.12rem"
    fontWeight: 450
    lineHeight: 1.55
  body:
    fontFamily: "Geist Variable, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 450
    lineHeight: 1.55
    fontFeature: "ss01, cv11"
  body-sm:
    fontFamily: "Geist Variable, system-ui, sans-serif"
    fontSize: "0.9rem"
    fontWeight: 450
    lineHeight: 1.5
  small:
    fontFamily: "Geist Variable, system-ui, sans-serif"
    fontSize: "0.88rem"
    fontWeight: 450
    lineHeight: 1.45
  caption:
    fontFamily: "Geist Variable, system-ui, sans-serif"
    fontSize: "0.82rem"
    fontWeight: 450
    lineHeight: 1.4
  label:
    fontFamily: "Geist Variable, system-ui, sans-serif"
    fontSize: "0.8rem"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "0.06em"
  micro:
    fontFamily: "Geist Variable, system-ui, sans-serif"
    fontSize: "0.74rem"
    fontWeight: 450
    lineHeight: 1.3
  label-caps:
    fontFamily: "Geist Variable, system-ui, sans-serif"
    fontSize: "0.72rem"
    fontWeight: 600
    lineHeight: 1
    letterSpacing: "0.1em"
rounded:
  hair: "2px"
  paper: "4px"
  xs: "6px"
  sm: "10px"
  md: "14px"
  lg: "22px"
  xl: "30px"
  pill: "99px"
components:
  button-primary:
    backgroundColor: "{colors.ultramarine}"
    textColor: "{colors.plane}"
    rounded: "{rounded.pill}"
    padding: "0 18px"
    height: "42px"
  button-primary-hover:
    backgroundColor: "{colors.ultramarine-deep}"
    textColor: "{colors.plane}"
  button-secondary:
    backgroundColor: "{colors.plane}"
    textColor: "{colors.ink}"
    rounded: "{rounded.pill}"
    padding: "0 18px"
    height: "42px"
  capsule:
    backgroundColor: "{colors.ultramarine}"
    textColor: "{colors.plane}"
    rounded: "{rounded.pill}"
    padding: "0 8px 0 22px"
    height: "48px"
  capsule-ink:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.plane}"
    rounded: "{rounded.pill}"
  tag:
    backgroundColor: "{colors.plane-2}"
    textColor: "{colors.ink-2}"
    typography: "{typography.micro}"
    rounded: "{rounded.pill}"
    padding: "2px 10px 2px 8px"
  tag-done:
    backgroundColor: "{colors.green-wash}"
    textColor: "{colors.green}"
  tag-running:
    backgroundColor: "{colors.ultramarine-wash}"
    textColor: "{colors.ultramarine}"
  tag-waiting:
    backgroundColor: "{colors.amber-wash}"
    textColor: "{colors.amber}"
  tag-stopped:
    backgroundColor: "{colors.red-wash}"
    textColor: "{colors.red}"
  input:
    backgroundColor: "{colors.plane}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "11px 14px"
  textarea:
    backgroundColor: "{colors.plane}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    padding: "11px 14px"
  panel:
    backgroundColor: "{colors.plane}"
    textColor: "{colors.ink}"
    rounded: "{rounded.xl}"
    padding: "26px 28px"
  inset-row:
    backgroundColor: "{colors.plane-2}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "12px 16px"
  notice:
    backgroundColor: "{colors.plane}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    padding: "14px 20px"
  rail:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.rail-text}"
    width: "252px"
    padding: "22px 14px 18px"
  rail-item:
    textColor: "{colors.rail-text}"
    rounded: "{rounded.sm}"
    padding: "10px 12px"
  rail-item-current:
    backgroundColor: "{colors.rail-current}"
    textColor: "{colors.plane}"
  segmented-on:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.plane}"
    rounded: "{rounded.pill}"
    padding: "7px 14px"
  venue-card:
    backgroundColor: "{colors.plane-2}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    padding: "18px 20px 20px"
  stage-mark:
    backgroundColor: "{colors.plane}"
    textColor: "{colors.ink-3}"
    size: "32px"
  stage-mark-now:
    backgroundColor: "{colors.ultramarine}"
    textColor: "{colors.plane}"
---

> **Current world (2026-12-14), overrides anything below that disagrees:** "The drafting table". The home screen is a scroll-driven 3D film of a paper being drafted (`web/src/three/film.ts`, `Landing.tsx`). Every app screen sits on a blueprint-blue table (`#1f2fd0`, deeper in dark) with a slow aurora, a grid and drifting pages (`three/ambient.ts`); content sits on frosted glass panes (light theme: white glass with dark ink over film blue; dark: navy glass over deeper blues; blue and cyan light only, no pink or violet; nav floats with no bar box) that are laid down in slow motion; red pencil `#ff5a47` marks review. The default theme is light.


# Design System: Prove

## Overview

**Creative North Star: "The Paper Gallery"**

Prove is a light gallery for one kind of object: the research paper. A cool grey ground (`ground`) holds white planes that rest on soft, long shadows; near-black ink carries the reading; and the paper itself appears as a real, lit Three.js sheet, fanned into a stack, arranged on a curved arc, or assembling itself stage by stage while it is written. Everything else in the interface is quiet so that object can be the one thing with weight.

The system is calm and dense enough for daily desk work. One dark rail on the left holds plain navigation and recent papers; the work area is a single column of rounded white planes with generous radius (30px) and staged, eased entrances. Colour is rationed: ultramarine marks what you can press, where focus is, and what is live now; red, amber and green appear only when a status means them, and each status is also said in words. Display type is Bricolage Grotesque, tight and heavy at large sizes; everything you read or operate is Geist.

Motion is graceful but never in the way: one exponential-out curve for everything, durations from 180ms to 900ms, a sub-second first-load intro that ignores the pointer, view transitions between screens, count-ups on numbers and shimmer placeholders. Under reduced motion every animation and transition stops and the 3D scene draws one still frame; without WebGL the real page images stand in.

**Key Characteristics:**
- Cool gallery-light ground with white planes lifted by long, low-opacity shadows.
- One 3D object, the paper, in three modes: gallery arc, tilting stack, stage-by-stage assembly.
- A single ultramarine for action, focus and "live now"; state colours only for state.
- Bricolage Grotesque display against Geist interface text.
- Pill-shaped controls, 30px planes, near-square paper corners.
- One easing curve (exponential-out), short durations, reduced motion fully still.

## Colors

A near-monochrome cool palette of ink on white and grey, with one saturated ultramarine and three state hues held back until they mean something.

### Primary
- **Gallery Ultramarine** (`ultramarine`): primary buttons, the capsule, the send icon, links, focus rings and caret, the selected tab underline, the checked venue, the current stage mark and the filling stage track, the running tag, and the brand mark's text lines. It names what is pressable, focused, or happening now.
- **Deep Ultramarine** (`ultramarine-deep`): hover state of every ultramarine fill.
- **Ultramarine Wash** (`ultramarine-wash`): selection highlight, focus halo (4px spread), running tag and ETA background, the dropzone hover, the current version row, the meta-review panel.
- **Ultramarine Line** (`ultramarine-line`): border of the "older version" notice.

### State
- **Proof Red** (`red`) with **Red Wash** and **Red Line**: failed or interrupted runs, high-severity flags, blockers, unmet requirements, deleted text in a change, problem text in the figure editor, and the unread count badge.
- **Amber** (`amber` for text, `amber-fill` for marks) with **Amber Wash**: queued and paused runs, medium severity, warnings. Amber text is the dark `amber` for contrast; `amber-fill` is used only for dots and the paused stage mark, where ink sits on top.
- **Ledger Green** (`green`) with **Green Wash** and **Green Line**: done runs, low severity, met requirements, inserted text, a finished stage track.

### Neutral
- **Gallery Ground** (`ground`): page background behind everything; also the intro curtain.
- **Ground Glow** (`ground-glow`): the lighter centre of the radial wash behind the 3D gallery and the sign-in screen.
- **Plane White** (`plane`): every panel, fieldset, card, input and the paper faces.
- **Plane Two** (`plane-2`): inset rows inside planes (evidence, flags, plan items, versions, desk checks), the score bar, the dropzone, quiet tags.
- **Ink** (`ink`): body text, the dark rail, the selected segment, done stage marks, the overall score chip, the ink capsule.
- **Ink Two** (`ink-2`) and **Ink Three** (`ink-3`): secondary reading text and supporting metadata, help text and table headers.
- **Placeholder Grey** (`ink-placeholder`): input placeholders only.
- **Line** (`line`) and **Line Two** (`line-2`): hairline dividers and table rules; control borders and the inactive stage ring.

### Floating bar
The rail is the one dark surface. Its greys are a separate small family: `rail-text` for items, `rail-muted` for section labels and secondary buttons, `rail-hover` and `rail-current` for item backgrounds, `rail-rule` for the user divider, `rail-sheet` for the back sheet of the brand mark, and `rail-idle` for a recent paper with no state. State dots in the rail use lifted versions of the state hues, legible on ink: `rail-green`, `rail-ultramarine` (running), `rail-red`; paused and queued use `amber-fill`.

### Named Rules
**The Pressable Blue Rule.** Ultramarine marks only what you can press, where focus is, or what is live now (the running stage, the selected tab, the current version). It is never decoration and never a verdict: pass, fail and warning belong to green, red and amber.

**The State In Words Rule.** Red, amber and green appear only on a status that means them, and every coloured status also carries a word ("Writing", "Stopped", "Waiting", "Done"). Colour never carries a state alone.

## Typography

**Display Font:** Bricolage Grotesque Variable (with Geist Variable, system-ui)
**Body Font:** Geist Variable (with system-ui), stylistic sets `ss01` and `cv11` on

**Character:** Bricolage is a characterful grotesque set tight (-0.02em to -0.04em) and heavy (600 to 650) where size lets it speak; Geist is a neutral, precise interface face that keeps dense research content readable.

### Hierarchy
- **Display XL** (650, clamp 2.6rem to 5.2rem, 0.98): the welcome headline on an empty account, max 11em wide.
- **Display** (650, clamp 2.6rem to 4.6rem, 1.02): the home page title.
- **Wordmark** (650, 3rem, 1): the "Prove" wordmark in the first-load intro only.
- **Headline** (650, clamp 2rem to 3.4rem, 1.02): every page `h1`, including the paper title beside its 3D stack.
- **Figure** (650, 2.6rem, 1, tabular): the headline number of a measurement.
- **Title Large** (600, 1.5rem): the live paper card title and the rail brand.
- **Title** (600, 1.28rem, 1.15): panel headings (`h2`).
- **Title Small** (600, 1.2rem): a measurement's heading.
- **Subtitle** (600, 1.08rem): `h3`. **Heading Small** (600, 0.98rem): `h4`.
- **Body Large** (450, 1.12rem): the welcome lead paragraph, max 58ch.
- **Body** (450, 15px, 1.55): all running text and controls. Reading measures are capped at 65 to 75ch.
- **Body Small** (0.9rem): tables, flag notes, captions under the gallery, figure names.
- **Small** (0.88rem): help and aside notes, the back link, download notes, fact labels.
- **Caption** (0.82rem): figure captions, the ETA chip, stage numbers, hints.
- **Label** (600, 0.8rem, 0.06em, uppercase): table headers.
- **Micro** (0.74rem): stage state words and recent-paper timestamps.
- **Label Caps** (600, 0.72rem, 0.1em, uppercase): the rail's "Recent" heading; the count badge numerals.

### Named Rules
**The Two Faces Rule.** Bricolage sets headings, legends, stage names, venue names, the headline number and the wordmark; Geist sets everything else. No third face, with one exception: LaTeX source in the Editor tab is set in the system's own monospace (`code`: ui-monospace, Cascadia Code, SF Mono, Consolas), never downloaded and never used outside the code pane.

**The Tabular Numbers Rule.** Every number that changes or compares (scores, counts, stage numbers, the gallery counter, tables, count-ups) uses tabular figures.

## Layout

A two-column shell: a sticky dark rail 252px wide and a work column with padding of 34px top, clamp(18px, 3.4vw, 52px) sides and 64px bottom, capped at 1400px. The work column is a vertical flow of planes with gaps of 22px to 28px; planes pad 26px 28px. The paper page header is a two-column grid (title text 1.25fr, 3D stack 0.9fr, min 280px); the home live card pairs an assembly scene (0.9fr) with its text (1.4fr). Collections use auto-fill grids (paper sheets min 220px, venues min 210px, figures min 260px, scores min 170px).

Responsive changes: at 1100px the paper header and live card collapse to one column; at 820px two-column heads stack; at 720px the places dock to the bottom of the screen; at 600px the work padding drops to 22px 14px, planes pad 18px with the 22px radius, stage state words hide, table columns 4 and 5 hide, and the 3D scenes shorten (gallery 320px, stack 250px, assembly 240px).

## Elevation & Depth

A layered system: planes float on the ground with long, soft, low-opacity shadows tinted by ink, and lift further on hover. Inside a plane, depth is tonal (inset rows in `plane-2`), not shadowed. The only real depth is the 3D paper: lit by a hemisphere light and one soft-shadowed key light, casting onto an invisible floor at 14% opacity, with ACES tone mapping.

### Shadow Vocabulary
- **Rest** (`--depth`): every plane at rest (panels, fieldsets, gallery, table, live card, paper sheets in the results grid).
- **Lift** (`--depth-hover`): hovered paper sheets, the intro sheet, the sign-in card, still page images.
- **Control lift**: an ink-tinted drop under hovered buttons; an ultramarine glow under hovered primary buttons and the capsule.
- **Focus halo**: a 4px `ultramarine-wash` spread on focused inputs and the checked venue; a 6px halo that breathes around the current stage mark.

### Named Rules
**The Lift On Hover Rule.** Surfaces rest on `--depth`; a pressable surface responds by rising (1px for buttons, 2px for venues, 6px and a slight turn for paper sheets) while its shadow lengthens. Nothing uses a hard, offset shadow.

**The One Object Rule.** The paper is the only 3D object: the scene, the page-turn loader and the mark's entrance. Interface surfaces never borrow perspective, tilt or extrusion; they stay planes.

## Shapes

Two corner languages that never mix: interface planes are soft and generous, paper is nearly square. Planes use `xl` (30px; 22px on small screens); notices, textareas, the dropzone, venue cards and score bars use `lg` (22px); inputs and inset rows use `md` (14px); rail items, quoted evidence and diff marks use `sm` (10px). Every button, tag, chip, segmented option and badge is a pill (`pill`); status dots, stage marks and icon buttons are circles. Paper sheets, page images and their blank stand-in use `paper` (4px). `xs` (6px) is for inline code, the focus outline, the mini progress track; `hair` (2px) rounds the ends of the stage track and the tab underline.

## Components

### Buttons
Tactile pills that rise slightly and settle back when pressed.
- **Shape:** pill (99px), min height 42px, padding 0 18px, weight 550.
- **Primary:** ultramarine fill, white text; hover deepens to `ultramarine-deep` with an ultramarine glow.
- **Secondary (default):** white with a `line-2` border; hover turns the border ink and lifts 1px with an ink-tinted shadow. Active scales to 0.98. A trailing arrow icon nudges up-right on hover.
- **Icon:** 42px circular variant; the bare icon button is a 40px circle that gains a `plane-2` fill on hover.
- **Link:** underlined ultramarine text, 4px underline offset.
- **Disabled:** 45% opacity, no lift.

### The Capsule (signature action)
The one main action of a view: a 48px ultramarine pill with a white round chip at its end holding an arrow; on hover the chip slides 3px and turns -45deg, on press the capsule scales to 0.98, and while busy the arrow becomes a spinner. An ink variant exists for secondary main actions.

### Tags and Chips
- **Style:** pill, micro type at weight 600, a 6px dot in the current colour before the word.
- **State:** done/low/ok in green wash, running in ultramarine wash (dot breathes), queued/paused/medium in amber wash, failed/interrupted/high in red wash, cancelled quiet grey. The count badge is a solid red pill with white numerals.

### Segmented Choice
Pill options with a `line-2` border; the chosen one fills ink with white text; hover darkens the border, press scales to 0.97.

### Cards / Containers
- **Corner Style:** `xl` (30px).
- **Background:** `plane`, with inset rows in `plane-2` at `md`.
- **Shadow Strategy:** `--depth` at rest (see Elevation).
- **Border:** none on planes; hairline `line` only on notices and the figure card.
- **Internal Padding:** 26px 28px (18px on small screens).
- **Notices:** `lg` radius, tinted by meaning (red, green or ultramarine wash with a matching line).

### Inputs / Fields
- **Style:** white, 1px `line-2` border, `md` radius (textareas `lg`, min height 170px), padding 11px 14px.
- **Hover:** border darkens to `ink-3`.
- **Focus:** ultramarine border and a 4px ultramarine-wash halo, no outline.
- **Dropzone:** dashed `line-2` on `plane-2`; hover tints ultramarine and lifts 1px.
- **Venue cards:** `plane-2` radio cards; checked turns white with an ultramarine border, halo and a 10px ultramarine dot.

### Navigation
The floating bar: a pill on `plane` (translucent, blurred, because pages scroll beneath it), 12px from the top. The mark and wordmark left; five places in the centre, the current one on an ink pill that slides to the next place during the view transition; right, the running paper (if any), Find (Ctrl or Cmd K, a dialog that jumps to any paper or place), the theme switch and sign out. There is no sidebar. Under 1180px inactive places show icons only; under 720px the places dock at the bottom of the screen. The mark is a sheet with a turned corner and a tick over an ultramarine second sheet; it is also the favicon.

### Tabs
Text tabs in `ink-3`, weight 550; the selected tab turns ink and grows a 2px ultramarine underline from its centre (scaleX, 350ms).

### Stage Track (signature)
Five stages as a track: a 2px line fills left to right in ultramarine to the current stage (green when the paper is done). Marks are 32px circles: waiting is white with a `line-2` ring and a number, done is ink with a check, now is ultramarine, scaled 1.12 with a breathing halo, stopped is red with a cross, paused is `amber-fill` with ink. Each stage says its state in a word under its name. A 6px mini track repeats this in the paper table.

### The Paper Object (signature)
A Three.js sheet (A4 / letter proportion, 1:1.294) with a white face and an off-white edge, in three modes. **Gallery:** each finished paper's first page on a curved arc (radius 6.2), the chosen one forward; sheets rise in staggered on entry, hover lifts a sheet, click brings it forward then opens it; the focus glides rather than jumps. **Stack:** up to seven real pages fanned and tilting toward the pointer. **Assembly:** a sheet that builds through the five stages: ultramarine outline lines, references orbiting in, body text, a figure, and finally an ultramarine ring stamp settling on the page. It renders only while visible, fades in over 600ms once ready, draws one still frame under reduced motion, and falls back to the real page images when WebGL is missing.

### Motion Pieces
- **Intro:** once per session, the mark turns into place in 3D, its tick is written, the wordmark rises, then a curtain lifts; gone by 1100ms. It ignores the pointer and the app renders beneath it.
- **Screen change:** the old view fades and blurs out (180ms), the new one rises in (320ms).
- **Staged reveal:** children of the work column settle in 14px with 60ms staggers.
- **Count-up:** numbers ease to their value in 650ms.
- **Loading:** inside a paper-shaped wait (home gallery, paper stack) three sheets turn over a spine (`PageTurn`); short text waits keep the shimmering pill bars.

## Dark Theme

The same gallery with the lights down. The theme follows `prefers-color-scheme` unless the switch at the foot of the rail says otherwise (System, Light, Dark: a radio group, arrow keys move it, kept in `localStorage` as `prove-theme`). `theme.ts` writes the resolved theme to `<html data-theme>`; styles.css holds the dark tokens twice, once under the media query (for `:root:not([data-theme="light"])`) and once under `[data-theme="dark"]`, so the right theme paints before any script runs. Only tokens change: components never test the theme.

| Token | Light | Dark | Role |
|---|---|---|---|
| `ground` | #eceef2 | #0e1015 | the page behind every plane |
| `plane` / `plane-2` | #ffffff / #f5f6f9 | #171a21 / #1e222b | panels; inset wells, gutters, the preview well |
| `ink` / `ink-2` / `ink-3` | #0b0d12 / #3b404b / #5f6573 | #eef0f5 / #c4c9d4 / #9ba2b1 | text: 15.3, 9.6 and 6.2 to 1 on dark planes |
| `line` / `line-2` | #dde0e7 / #c9cdd6 | #2b303b / #3b4250 | hairlines; control borders |
| `ultra` | #3346ff | #3346ff | unchanged as a fill: white on it is 6.1 to 1 |
| `ultra-ink` | #3346ff | #9aa5ff | ultramarine as text, links and the focus ring (7.6 to 1 on dark) |
| `ultra-soft` | #e9ecff | #1d2252 | the live wash (running tag, ETA, pulse) |
| `red` / `red-soft` | #c8323a / #fdeaea | #ff8a8e / #3a171b | stopped, failed, removed words (7.0 to 1 on its wash) |
| `amber` / `amber-soft` | #9a5c00 / #fdf2dc | #f5b94a / #36290f | waiting, paused (8.1 to 1) |
| `green` / `green-soft` | #15805a / #e1f4eb | #5ad6a0 / #10301f | done, kept, added words (7.9 to 1) |
| `on-ink` | #ffffff | #0b0d12 | text on an ink or state fill (the count badge, a chosen segment, approve and reject when pressed) |
| `placeholder` | #737a88 | #8a91a0 | 5.5 to 1 on a dark plane |
| `rail` | #0b0d12 | #07080b | the rail stays the darkest surface in both themes |

### Named Rules
**The Same Blue Rule.** Ultramarine never changes as a fill, so a primary action looks identical in both themes. Where it is read as text or as the focus ring it switches to `ultra-ink`, because #3346ff on a dark plane is only 3.1 to 1.

**The Lifted States Rule.** On dark, red, amber and green are lifted to pastel hues and their washes sink to deep tints, so each state word keeps at least 7 to 1 on its own wash; text placed on a state fill turns dark (`on-ink`). Every pair in the table meets WCAG AA (4.5 to 1 for text, 3 to 1 for the focus ring).

**The White Page Rule.** Pages of the paper stay white in both themes (sheets, previews, the 3D stack); only the room around them darkens.

**The Denser Shadow Rule.** The 3D scene reads `--scene-shadow` (0.08 light, 0.42 dark) for the floor shadow's opacity, lowers the bounce light from the ground (#1a1d26) and raises the key light a little, so the white sheets keep their footing on the dark ground. It listens for the `prove:theme` event and redraws once.

### Editor and review components
- **Editor tab:** a file row (pills; the open file is ink-filled; `•` unsaved, `◦` saved draft), an action row (Save, Compile in ultramarine, Discard drafts, a status line with a green, amber or ultramarine dot), compile errors as red-washed buttons that jump to their line, then the split: CodeMirror on `plane`, the paper's pages in a `plane-2` well. Code colours are tokens too (`code-keyword`, `code-comment`, `code-string`, `code-number`, `code-bracket`, `code-active`).
- **Splitter:** a 12px `plane-2` bar with a short grip that turns ultramarine on hover, focus or drag. It is a focusable `separator` with `aria-valuenow`; arrow keys move it 2% (Shift 10%), Home and End go to the limits, double-click resets. Below 900px the panes stack and the splitter hides.
- **Word diff:** removed words struck through on the red wash, added words on the green wash in 550 weight; screen readers hear "removed" and "added".
- **Proposal card:** grouped by section, each edit a bordered card whose approve or reject choice tints it green or red; a sticky pill bar at the bottom applies the chosen decisions in one go.
- **Decision record:** one row per decision with a "You" chip (ultramarine wash) or an "Autopilot" chip (neutral), the action in bold, the version it made and when.

## Do's and Don'ts

### Do:
- **Do** use ultramarine only for primary actions, links, focus, the selected or current item, and live progress.
- **Do** pair every red, amber or green status with its word.
- **Do** ease everything with `--ease` (cubic-bezier(0.16, 1, 0.3, 1)): 200ms for colour, 350ms to 450ms for lifts and chips, 600ms for entrances, 900ms for track fills.
- **Do** make every animation stop under `prefers-reduced-motion`, and give the 3D scene a still frame and an image fallback.
- **Do** keep paper corners at 4px and interface planes at 30px.
- **Do** set changing or compared numbers in tabular figures.

### Don't:
- **Don't** use ultramarine as decoration, background fill for a section, or to mean "good".
- **Don't** introduce a second accent hue, gradient text, or neon glows on the dark rail beyond the lifted state dots.
- **Don't** add a 3D, tilted or perspective treatment to anything but the paper.
- **Don't** use hard, offset shadows; depth is soft and long.
- **Don't** add a third typeface or set long text in Bricolage.
- **Don't** let any motion delay a click: the intro ignores input and transitions never gate navigation.
