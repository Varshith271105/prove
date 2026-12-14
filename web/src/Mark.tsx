/** The Prove mark: a sheet with a turned corner, proofed with a tick, over a second sheet. With `draw`, the tick is
 * written on. The same shapes are the favicon in index.html. */
export function Mark({ size = 30, draw = false }: { size?: number; draw?: boolean }) {
  return (
    <svg className={draw ? "mark draw" : "mark"} viewBox="0 0 32 32" width={size} height={size} aria-hidden>
      <rect className="mark-under" x="8" y="3" width="19" height="24" rx="4" />
      <path className="mark-sheet" d="M8 6h9.5L25 13.5V26a4 4 0 0 1-4 4H8a4 4 0 0 1-4-4V10a4 4 0 0 1 4-4Z" />
      <path className="mark-fold" d="M17.5 6 25 13.5h-5a2.5 2.5 0 0 1-2.5-2.5Z" />
      <path className="mark-tick" d="m9.5 21 4 4 7-8" pathLength={1} />
    </svg>
  );
}

/** Loading, as pages turning: three sheets flip over a spine in 3D. */
export function PageTurn({ label }: { label: string }) {
  return (
    <div className="turn" role="status">
      <div className="turn-book" aria-hidden><span /><span /><span /></div>
      <p>{label}</p>
    </div>
  );
}
