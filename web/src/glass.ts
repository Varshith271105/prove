import { useEffect } from "react";

const PANES = ".panel, fieldset, .paper-table, .gallery-caption, .live-card, .signin-card, .import, .figure-card, .venue";

/** The glass panes answer the pointer: a shine follows it and the pane leans toward it (less the bigger it is).
 * No leaning while someone is typing in the pane, or under reduced motion. */
export function useGlass() {
  useEffect(() => {
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let lit: HTMLElement | null = null;
    const rest = () => {
      for (const name of ["--mx", "--my", "--rx", "--ry"]) lit?.style.removeProperty(name);
      lit = null;
    };
    const move = (event: PointerEvent) => {
      if (event.pointerType !== "mouse") return;
      const pane = (event.target as Element).closest<HTMLElement>(PANES);
      if (pane !== lit) rest();
      if (!pane) return;
      lit = pane;
      const box = pane.getBoundingClientRect();
      const x = event.clientX - box.left, y = event.clientY - box.top;
      pane.style.setProperty("--mx", `${x}px`);
      pane.style.setProperty("--my", `${y}px`);
      const lean = still || pane.matches(":focus-within") ? 0 : Math.min(4, 1400 / Math.max(box.width, box.height));
      pane.style.setProperty("--rx", `${(0.5 - y / box.height) * lean}deg`);
      pane.style.setProperty("--ry", `${(x / box.width - 0.5) * lean}deg`);
    };
    document.addEventListener("pointermove", move);
    document.documentElement.addEventListener("pointerleave", rest);
    return () => {
      rest();
      document.removeEventListener("pointermove", move);
      document.documentElement.removeEventListener("pointerleave", rest);
    };
  }, []);
}
