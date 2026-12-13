import { useEffect, useRef, useState } from "react";

export const reducedMotion = () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** The first-load moment: the wordmark rises while a sheet slides under it, then the curtain lifts. Once per session,
 * under a second, and never in the way: it ignores the pointer, and the app renders beneath it from the start. */
export function Preloader() {
  const [show, setShow] = useState(() => !reducedMotion() && !sessionStorage.getItem("prove:intro"));
  useEffect(() => {
    if (!show) return;
    sessionStorage.setItem("prove:intro", "1");
    const timer = setTimeout(() => setShow(false), 900);
    return () => clearTimeout(timer);
  }, [show]);
  if (!show) return null;
  return (
    <div className="intro" aria-hidden>
      <div className="intro-sheet" />
      <p className="intro-word">{"Prove".split("").map((ch, i) => <span key={i} style={{ ["--i" as string]: i }}>{ch}</span>)}</p>
    </div>
  );
}

/** A number that counts up to its value when it first appears (or changes), in about half a second. */
export function useCountUp(value: number, decimals = 0) {
  const [shown, setShown] = useState(reducedMotion() ? value : 0);
  const from = useRef(0);
  useEffect(() => {
    if (reducedMotion() || !Number.isFinite(value)) {
      setShown(value);
      return;
    }
    const start = performance.now();
    const begin = from.current;
    let frame = 0;
    const tick = (t: number) => {
      const p = Math.min((t - start) / 650, 1);
      const eased = 1 - Math.pow(1 - p, 4);
      setShown(begin + (value - begin) * eased);
      if (p < 1) frame = requestAnimationFrame(tick);
      else from.current = value;
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value]);
  return shown.toFixed(decimals);
}

export function CountUp({ value, decimals = 0, suffix = "" }: { value: number; decimals?: number; suffix?: string }) {
  const shown = useCountUp(value, decimals);
  return <span className="count-up">{shown}{suffix}</span>;
}
