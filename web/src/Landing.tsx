import { useEffect, useRef } from "react";
import { Link } from "./lib.tsx";
import { Mark } from "./Mark.tsx";

// The same words the film is cut to; kept here so the page reads without WebGL.
const CHAPTERS = [
  ["Notes", "It starts as a mess.", "Method scribbles, a results table, three figures and a deadline. Hand over all of it. Scroll to watch it become a paper."],
  ["Outline", "Your notes find an order.", "Every scrap is pulled into a structure first: title, abstract, the sections your venue expects."],
  ["Sources", "Every claim gets a source.", "References are looked up and tied to the sentence that needs them. What can't be verified is reported."],
  ["Writing", "Then it gets written.", "Section by section, in the venue's own template, with your figures and your numbers."],
  ["Review", "Then it gets marked up.", "A reviewer pass circles the weak sentence and asks the question your referee would ask."],
  ["Paper", "A draft you can submit, after you read it.", "PDF, LaTeX project and the review report. The claims are still yours to check."],
] as const;
const STOPS = [0, 0.25, 0.46, 0.62, 0.8, 1]; // where in the scroll each chapter reads best

/** The home screen: one scroll-driven shot of a paper being drafted. The 3D code loads only here. */
export function Landing() {
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    document.title = "Prove";
    let stop = () => {};
    let gone = false;
    const show = () => root.current!.querySelectorAll<HTMLElement>(".chapter").forEach((el, i) => {
      el.style.opacity = i === 0 ? "1" : "0"; // no WebGL: the first words stay readable
    });
    import("./three/film.ts").then(({ startFilm }) => {
      if (gone || !root.current) return;
      const all = <T extends Element>(selector: string) => [...root.current!.querySelectorAll<T & HTMLElement>(selector)];
      try {
        stop = startFilm(root.current.querySelector("canvas")!, all(".chapter"), all("nav b"));
      } catch {
        show();
      }
    }, show);
    return () => { gone = true; stop(); };
  }, []);

  const jump = (at: number) => window.scrollTo({
    top: at * (document.documentElement.scrollHeight - window.innerHeight),
    behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
  });

  return (
    <div className="film" ref={root}>
      <canvas aria-hidden />
      <header>
        <Link to="/" className="brand"><Mark /><span>Prove</span></Link>
        <div className="film-links">
          <Link to="/papers">Your papers</Link>
          <Link to="/new" className="film-go">Start your paper</Link>
        </div>
      </header>
      <main id="main">
        {CHAPTERS.map(([name, title, body]) => (
          <section key={name} className="chapter"><h1>{title}</h1><p>{body}</p></section>
        ))}
      </main>
      <nav aria-label="Chapters">
        {CHAPTERS.map(([name], i) => (
          <button key={name} type="button" aria-label={name} onClick={() => jump(STOPS[i]!)}><i><b /></i><span>{name}</span></button>
        ))}
      </nav>
      <div className="film-track" />
    </div>
  );
}
