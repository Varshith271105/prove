/** The gallery sheet flies into the paper's page stack. The sheets live inside WebGL canvases, so a flat copy of the
 * page travels between the two places the scene (three/scene.ts) draws them. The page opens at once; nothing waits. */
import { navigate } from "./lib.tsx";

const HEIGHT = 2.1 * 1.294; // the scene's sheet
const TAN = Math.tan((16 * Math.PI) / 180); // half of its 32 degree camera

/** Where a sheet facing a scene's camera lands on screen. */
function sheetBox(scene: DOMRect, distance: number, lift: number, shift = 0) {
  const unit = scene.height / (2 * distance * TAN); // pixels per scene unit at that depth
  const height = HEIGHT * unit;
  const width = height / 1.294;
  return {
    left: `${scene.left + scene.width / 2 + shift * unit - width / 2}px`,
    top: `${scene.top + scene.height / 2 + lift * unit - height / 2}px`,
    width: `${width}px`,
    height: `${height}px`,
  };
}

export function openPaper(id: string, src: string, papers: number) {
  const gallery = document.querySelector(".scene-gallery")?.getBoundingClientRect();
  const to = `/papers/${id}`;
  if (!gallery || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return navigate(to);
  document.querySelector(".flight")?.remove();

  const sheet = document.createElement("img");
  sheet.src = src;
  sheet.alt = "";
  sheet.className = "flight";
  // the chosen sheet stands 1.1 forward of a camera that sits a little higher than it
  const from = sheetBox(gallery, (papers > 3 ? 7.4 : 6.8) - 1.1, 0.25);
  Object.assign(sheet.style, from);
  document.body.append(sheet);
  document.body.classList.add("flying");
  navigate(to);

  const end = () => { sheet.remove(); if (!document.querySelector(".flight")) document.body.classList.remove("flying"); };
  const started = performance.now();
  let at: Record<string, string> = from;
  let flown = Promise.resolve<unknown>(null);
  let aimed = "";
  let arrived = false;
  // Aim at the stack's place as soon as the loading page shows it, correct once the real stack is drawn, then fade.
  const land = () => {
    if (!sheet.isConnected) return;
    const late = performance.now() - started > 2500;
    // the view transition changes the address a frame or two after navigate() returns
    if (window.location.pathname === to) arrived = true;
    else if (arrived || late) return end();
    else return void requestAnimationFrame(land);
    const stack = document.querySelector(".scene-stack, .skeleton-stack");
    const ready = stack?.classList.contains("is-ready");
    if (stack) {
      const rect = stack.getBoundingClientRect();
      const box = sheetBox(rect, 6.3, 0.1, rect.width / rect.height < 1.1 ? 0.1 : -0.35);
      const key = Object.values(box).join();
      if (key !== aimed) {
        const next = { ...box, transform: "perspective(900px) rotateY(-16deg) rotate(-4deg)" };
        flown = sheet.animate([{ transform: "none", ...at }, next],
          { duration: aimed ? 260 : 620, easing: "cubic-bezier(0.16, 1, 0.3, 1)", fill: "forwards" }).finished;
        at = next;
        aimed = key;
      }
    }
    if (!ready && !late) return void requestAnimationFrame(land);
    void flown.then(() => {
      document.body.classList.remove("flying"); // the stack fades in under the sheet
      return sheet.animate({ opacity: 0 }, { duration: 220, fill: "forwards" }).finished;
    }).then(end);
  };
  requestAnimationFrame(land);
}
