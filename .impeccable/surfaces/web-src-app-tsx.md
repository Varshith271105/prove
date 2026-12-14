---
version: 1
slug: "web-src-app-tsx"
primary_target: "web/src/App.tsx"
related_targets: []
---

Mode: Operate. Build path: code-led (no image generation). Scope: the whole web app (shell, papers, live run, paper page and its tabs, new paper, sign-in, venues, system).

Audience and job: researchers hand over notes and files, watch or leave, return to a checked paper with its measurements, revise it and download it. Used daily, at a desk, by day and late at night.

Constraints from the user: replace everything but the name and features; no motion that slows a click; no dark neon AI look; nothing childish; every feature easy to find. Reference: Awwwards portfolio winners (Three.js, WebGL, GSAP, curved 3D panels, sculpted 3D objects, page transitions, microinteractions).

## Direction contract

THESIS: the paper is a physical object you watch being made and can turn in your hand; Prove refuses the flat SaaS card dashboard.
OWN-WORLD: cool gallery-light ground #eceef2 with white planes, near-black ink #0b0d12, one ultramarine #3346ff for actions only, state colours (red #e5484d, amber #f2a81d, green #23a26d) only where they mean something; Bricolage Grotesque for display at large sizes, Geist for interface text; a live Three.js paper object as the one signature.
STORY: see your papers as real pages floating in space, open one and turn its pages, read its scores, revise and download; during a run, watch the document assemble stage by stage.
FIRST VIEWPORT: floating top bar with a Ctrl K finder, no sidebar; papers page leads with a curved 3D gallery of each paper's first page (selected one forward), the list of papers with their facts below; paper page leads with the title at display size beside a tiltable 3D stack of its real pages, actions and tabs directly under.
FORM: user-pinned direction, seed: none (pinned) "Take reference from those and make 3D 3D things and animations, loadings. Everything should be very graceful." Motion grammar: one first-load intro under 1s that never blocks input, view transitions between screens, staged reveals, count-ups, shimmer placeholders; eased exponential-out, 200-600ms; still under reduced motion; WebGL falls back to the page images.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
