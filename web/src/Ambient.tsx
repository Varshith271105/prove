import { useEffect, useRef } from "react";

/** Loose pages drifting slowly over the table, behind every app screen. */
export function Ambient() {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    let stop = () => {};
    let gone = false;
    import("./three/ambient.ts").then(({ startAmbient }) => {
      if (gone || !canvas.current) return;
      try {
        stop = startAmbient(canvas.current);
      } catch {
        // no WebGL: the table stays bare
      }
    }, () => {});
    return () => { gone = true; stop(); };
  }, []);
  return <canvas ref={canvas} className="ambient" aria-hidden />;
}
