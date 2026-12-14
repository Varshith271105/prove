/** Positions on the gallery's ring are unbounded numbers; a paper's index is the position modulo the count. */
export const wrap = (at: number, n: number) => ((Math.round(at) % n) + n) % n;

/** How far round the ring sheet `i` sits from the front, the short way: within half a turn either side. */
export const around = (i: number, focus: number, n: number) => {
  const d = (((i - focus) % n) + n) % n;
  return d > n / 2 ? d - n : d;
};
