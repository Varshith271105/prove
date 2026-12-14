import { useEffect, useRef, useState } from "react";
import type { Mode } from "./scene.ts";

const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const webgl = (() => {
  let ok: boolean | null = null;
  return () => {
    if (ok === null) {
      try {
        ok = Boolean(document.createElement("canvas").getContext("webgl2") ?? document.createElement("canvas").getContext("webgl"));
      } catch {
        ok = false;
      }
    }
    return ok;
  };
})();

/** The paper as a 3D object. The 3D code loads only when this is on screen; until it is ready, and wherever WebGL is
 * missing, the page images stand in, so nothing waits on it. */
export function PaperScene({ mode, pages, step, active, onPick, onTurn, label, className = "" }: {
  mode: Mode; pages: string[]; step?: number; active?: number; onPick?: (index: number) => void; onTurn?: (index: number) => void; label: string; className?: string;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const handle = useRef<{ update: (o: Parameters<typeof import("./scene.ts").createScene>[1]) => void; dispose: () => void } | null>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(!webgl());
  const pick = useRef(onPick);
  pick.current = onPick;
  const turned = useRef(onTurn);
  turned.current = onTurn;

  useEffect(() => {
    if (failed || !canvas.current) return;
    let cancelled = false;
    import("./scene.ts").then(({ createScene }) => {
      if (cancelled || !canvas.current) return;
      try {
        handle.current = createScene(canvas.current, { mode, pages, step, active, onPick: (i) => pick.current?.(i), onTurn: (i) => turned.current?.(i), still: reducedMotion() });
        requestAnimationFrame(() => !cancelled && setReady(true));
      } catch {
        setFailed(true);
      }
    }, () => setFailed(true));
    return () => {
      cancelled = true;
      handle.current?.dispose();
      handle.current = null;
    };
    // the scene is created once; later prop changes go through update()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [failed]);

  useEffect(() => {
    handle.current?.update({ mode, pages, step, active, onPick: (i) => pick.current?.(i), onTurn: (i) => turned.current?.(i), still: reducedMotion() });
  }, [mode, pages, step, active]);

  return (
    <div className={`scene scene-${mode} ${ready ? "is-ready" : ""} ${className}`} role="img" aria-label={label}>
      {!failed && <canvas ref={canvas} aria-hidden />}
      {(!ready || failed) && (
        <div className="scene-still" aria-hidden>
          {pages.slice(0, mode === "gallery" ? 5 : 3).map((src, i) => <img key={src} src={src} alt="" style={{ ["--i" as string]: i }} />)}
          {pages.length === 0 && <span className="scene-blank" />}
        </div>
      )}
    </div>
  );
}
