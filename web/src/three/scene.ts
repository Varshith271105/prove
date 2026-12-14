/**
 * The paper as a 3D object (Three.js). Three modes, one scene:
 *   gallery   the papers' first pages on a curved arc, the chosen one forward; hover lifts, click opens
 *   stack     one paper's pages fanned in a loose stack that tilts toward the pointer
 *   assembly  a sheet that builds itself through the five stages while a paper is being written
 * Renders only while visible and the tab is shown; under reduced motion it draws a single still frame.
 */
import * as THREE from "three";
import { around, wrap } from "./ring.ts";

export type Mode = "gallery" | "stack" | "assembly";
export interface SceneOptions {
  mode: Mode;
  pages: string[]; // image URLs: gallery = one per paper, stack = the paper's pages
  step?: number; // assembly: the current stage, 1 to 5 (6 when done)
  active?: number; // gallery: the paper brought forward
  onPick?: (index: number) => void;
  onTurn?: (index: number) => void; // gallery: the ring was spun by hand to this paper
  still?: boolean; // reduced motion: one frame, no animation
}

const PAPER = { w: 2.1, h: 2.1 * 1.294 }; // A4 / US letter proportions
const INK = new THREE.Color("#0b0d12");
const ULTRA = new THREE.Color("#3346ff");
const ease = (t: number) => 1 - Math.pow(1 - Math.min(Math.max(t, 0), 1), 4); // exponential-out feel

/** A paper texture drawn in code when no page image exists yet (writing, or a fallback). */
function draftTexture(lines: number, figure: boolean, title = true): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = Math.round(512 * 1.294);
  const g = c.getContext("2d")!;
  g.fillStyle = "#ffffff";
  g.fillRect(0, 0, c.width, c.height);
  g.fillStyle = "#0b0d12";
  if (title) {
    g.fillRect(60, 60, 300, 18);
    g.fillRect(60, 90, 210, 12);
  }
  let y = 140;
  for (let i = 0; i < lines; i++) {
    if (figure && i === 6) {
      g.fillStyle = "#dfe3ff";
      g.fillRect(60, y, 392, 120);
      g.strokeStyle = "#3346ff";
      g.lineWidth = 4;
      g.beginPath();
      g.moveTo(80, y + 100);
      g.bezierCurveTo(160, y + 20, 260, y + 90, 430, y + 30);
      g.stroke();
      g.fillStyle = "#0b0d12";
      y += 140;
    }
    const w = i % 7 === 6 ? 220 : 392 - ((i * 37) % 60);
    g.globalAlpha = 0.72;
    g.fillRect(60, y, w, 7);
    g.globalAlpha = 1;
    y += 16;
    if (y > c.height - 60) break;
  }
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 8;
  return tex;
}

/** Thin grey type fades away when a page is drawn small. Multiplying the page by itself darkens the ink and leaves
 * the paper white. */
function darken(texture: THREE.Texture) {
  const img = texture.image as HTMLImageElement;
  const c = document.createElement("canvas");
  c.width = img.width;
  c.height = img.height;
  const g = c.getContext("2d")!;
  g.drawImage(img, 0, 0);
  g.globalCompositeOperation = "multiply";
  g.drawImage(img, 0, 0);
  g.drawImage(img, 0, 0);
  texture.image = c;
  texture.needsUpdate = true;
}

function sheet(texture: THREE.Texture | null): THREE.Mesh {
  const geo = new THREE.BoxGeometry(PAPER.w, PAPER.h, 0.012);
  const side = new THREE.MeshStandardMaterial({ color: 0xf7f7f5, roughness: 0.9 });
  // The printed face is unlit and not tone-mapped, so paper stays paper-white and ink stays crisp; the edges and the
  // shadow carry the depth.
  const face = new THREE.MeshBasicMaterial({ color: 0xffffff, map: texture ?? undefined, toneMapped: false });
  const mesh = new THREE.Mesh(geo, [side, side, side, side, face, side]);
  mesh.castShadow = true;
  return mesh;
}

export function createScene(canvas: HTMLCanvasElement, initial: SceneOptions) {
  let options = initial;
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
  renderer.setPixelRatio(2); // supersampled even on a 1x screen, or the small type smears
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.VSMShadowMap; // soft, blurred by the shadow radius below

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(32, 1, 0.1, 100);
  camera.position.set(0, 0.2, 9);

  // The ground colour and the floor shadow follow the theme: on the light ground a faint grey shadow is enough; on the
  // dark ground the shadow must be much denser to read, and the light bounced up from below is darker and cooler.
  const hemi = new THREE.HemisphereLight(0xffffff, 0xd9dce4, 2.1);
  scene.add(hemi);
  const key = new THREE.DirectionalLight(0xffffff, 2.2);
  key.position.set(1.5, 8, 4);
  key.castShadow = true;
  key.shadow.mapSize.set(1024, 1024);
  key.shadow.radius = 12;
  key.shadow.blurSamples = 16;
  Object.assign(key.shadow.camera, { left: -8, right: 8, top: 8, bottom: -8 });
  scene.add(key);
  const shadow = new THREE.ShadowMaterial({ opacity: 0.08 });
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(40, 40), shadow);
  floor.rotation.x = -Math.PI / 2;
  floor.position.y = -PAPER.h / 2 - 0.55;
  floor.receiveShadow = true;
  scene.add(floor);
  const applyTheme = () => {
    const dark = document.documentElement.dataset.theme === "dark";
    const opacity = Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--scene-shadow"));
    shadow.opacity = Number.isFinite(opacity) && opacity > 0 ? opacity : dark ? 0.42 : 0.08;
    hemi.groundColor.set(dark ? 0x1a1d26 : 0xd9dce4);
    hemi.intensity = dark ? 1.7 : 2.1;
    key.intensity = dark ? 2.6 : 2.2; // a stronger key keeps the white sheets crisp against the dark ground
  };
  applyTheme();

  const root = new THREE.Group();
  scene.add(root);
  const loader = new THREE.TextureLoader();
  const textures = new Map<string, THREE.Texture>();
  const failed = new Set<string>();
  // A page that cannot be loaded stays a plain white sheet instead of turning black.
  const load = (url: string): THREE.Texture | null => {
    if (failed.has(url)) return null;
    let tex = textures.get(url);
    if (!tex) {
      const made: THREE.Texture = loader.load(url, (loaded) => { darken(loaded); wake(); }, undefined, () => {
        failed.add(url);
        textures.delete(url);
        for (const m of sheets) {
          for (const x of (Array.isArray(m.material) ? m.material : [m.material]) as THREE.MeshStandardMaterial[]) {
            if (x.map === made) { x.map = null; x.needsUpdate = true; }
          }
        }
        wake();
      });
      tex = made;
      tex.colorSpace = THREE.SRGBColorSpace;
      tex.anisotropy = renderer.capabilities.getMaxAnisotropy();
      textures.set(url, tex);
    }
    return tex;
  };

  let sheets: THREE.Mesh[] = [];
  let extras: THREE.Object3D[] = [];
  const pointer = new THREE.Vector2(0, 0);
  const target = new THREE.Vector2(0, 0);
  let hovered = -1;
  let built = performance.now();

  function clear() {
    for (const m of [...sheets, ...extras]) {
      root.remove(m);
      m.traverse((o) => {
        if (o instanceof THREE.Mesh) {
          o.geometry.dispose();
          for (const mat of [o.material].flat()) mat.dispose();
        }
      });
    }
    sheets = [];
    extras = [];
  }

  // gallery: a wide stage lets the front page fill the height; a narrow one steps back so the neighbours still show
  function fitCamera() {
    if (options.mode === "gallery") camera.position.z = camera.aspect < 1.5 ? 7 : 6.3;
  }

  function build() {
    clear();
    built = performance.now();
    if (options.mode === "gallery") {
      const n = Math.max(options.pages.length, 1);
      options.pages.forEach((url) => {
        const s = sheet(load(url));
        root.add(s);
        sheets.push(s);
      });
      camera.position.set(0, 0.1, 6.3);
      fitCamera();
    } else if (options.mode === "stack") {
      turned = 0;
      canvas.style.cursor = options.pages.length > 1 ? "pointer" : "";
      const pages = options.pages.slice(0, 7);
      pages.forEach((url, i) => {
        const s = sheet(load(url));
        s.position.z = -i * 0.08;
        root.add(s);
        sheets.push(s);
      });
      camera.position.set(0, 0.1, 6.3);
    } else {
      const step = options.step ?? 1;
      const s = sheet(step >= 6 && options.pages[0] ? load(options.pages[0]) : draftTexture(step >= 4 ? 40 : 0, step >= 3, step >= 2));
      root.add(s);
      sheets.push(s);
      if (step === 1) { // the outline: the sheet's skeleton drawn in ultramarine lines
        const edges = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(PAPER.w, PAPER.h, 0.01)),
          new THREE.LineBasicMaterial({ color: ULTRA }));
        extras.push(edges);
        for (let i = 0; i < 9; i++) {
          const bar = new THREE.Mesh(new THREE.PlaneGeometry(1.5 - (i % 3) * 0.3, 0.035), new THREE.MeshBasicMaterial({ color: ULTRA, transparent: true, opacity: 0.55 }));
          bar.position.set(-0.15 + (i % 3) * 0.1 * 0, 0.9 - i * 0.22, 0.02);
          extras.push(bar);
        }
      }
      if (step === 2) { // the literature: references orbiting in toward the sheet
        for (let i = 0; i < 14; i++) {
          const card = new THREE.Mesh(new THREE.BoxGeometry(0.42, 0.55, 0.01), new THREE.MeshStandardMaterial({ color: i % 4 ? 0xffffff : 0xdfe3ff, roughness: 0.8 }));
          card.userData.orbit = { r: 2.0 + (i % 3) * 0.35, a: (i / 14) * Math.PI * 2, y: ((i * 53) % 100) / 100 - 0.5, speed: 0.25 + (i % 5) * 0.04 };
          card.castShadow = true;
          extras.push(card);
        }
      }
      if (step === 5) { // the review: a ring stamp settles on the page
        const ring = new THREE.Mesh(new THREE.TorusGeometry(0.42, 0.045, 16, 64), new THREE.MeshStandardMaterial({ color: ULTRA, roughness: 0.4, metalness: 0.1 }));
        ring.position.set(0.55, -0.85, 0.6);
        ring.userData.stamp = true;
        extras.push(ring);
      }
      for (const e of extras) root.add(e);
    }
    wake();
  }

  function layout(t: number) {
    const since = (performance.now() - built) / 1000;
    if (options.mode === "gallery") {
      const n = sheets.length;
      const active = options.active ?? 0;
      // a ring of pages: the focus glides round to the chosen one, and the far side rises so it shows over the front
      focus += (goal - focus) * (options.still ? 1 : 0.09);
      const radius = Math.max(3.4, (n * 2.5) / (Math.PI * 2));
      const spread = Math.min(1.7, Math.max(1, camera.aspect * 0.65)); // wide canvas, wide ring: or the sides hide behind each other
      sheets.forEach((s, i) => {
        const offset = around(i, focus, n);
        const angle = (offset / n) * Math.PI * 2;
        const near = Math.max(0, 1 - Math.abs(offset));
        const enter = options.still ? 1 : ease(since * 1.4 - Math.abs(offset) * 0.08);
        const lift = i === hovered ? 0.18 : 0;
        s.position.x = Math.sin(angle) * radius * spread;
        s.position.z = Math.cos(angle) * radius - radius + near * 1.1 + lift;
        s.position.y = (1 - enter) * -1.6 + lift * 0.6 + (1 - Math.cos(angle)) * 0.55 + Math.sin(t * 0.6 + i) * 0.03;
        s.rotation.y = Math.sin(angle) * 0.6 + target.x * 0.1 * (0.5 + near); // never turns its blank back to you
        s.rotation.x = target.y * 0.05;
      });
      root.rotation.y = target.x * 0.06;
    } else if (options.mode === "stack") {
      const n = sheets.length;
      sheets.forEach((s, i) => {
        const fan = options.still ? 1 : ease(since * 1.1 - i * 0.06);
        // place in the pile after turning: the turned page glides to the back
        const want = (i - turned + n) % n;
        const at = (s.userData.at as number | undefined) ?? want;
        const now = options.still ? want : at + (want - at) * 0.14;
        s.userData.at = now;
        const lift = Math.sin(Math.PI * Math.min(1, Math.abs(want - now) / Math.max(1, n - 1))) * 0.6;
        s.position.x = fan * now * 0.16;
        s.position.y = fan * -now * 0.05 + lift + (options.still ? 0 : Math.sin(t * 0.7) * 0.02);
        s.position.z = -now * 0.08;
        s.rotation.z = fan * (now - (n - 1) / 2) * -0.035;
      });
      root.rotation.y = -0.28 + target.x * 0.35;
      root.rotation.x = 0.08 - target.y * 0.22;
      root.position.x = camera.aspect < 1.1 ? 0.1 : -0.35;
    } else {
      const s = sheets[0]!;
      const enter = options.still ? 1 : ease(since * 1.2);
      s.position.y = (1 - enter) * -1 + Math.sin(t * 0.8) * 0.04;
      root.rotation.y = -0.32 + Math.sin(t * 0.25) * 0.12 + target.x * 0.25;
      root.rotation.x = 0.06 - target.y * 0.15;
      for (const e of extras) {
        const orbit = e.userData.orbit;
        if (orbit) {
          const a = orbit.a + t * orbit.speed;
          const pull = 1 - 0.18 * (0.5 + 0.5 * Math.sin(t * 0.6 + orbit.a));
          e.position.set(Math.cos(a) * orbit.r * pull, orbit.y * 1.6, Math.sin(a) * orbit.r * pull);
          e.rotation.y = -a + Math.PI / 2;
        }
        if (e.userData.stamp) e.position.z = 0.04 + (1 - ease(since * 1.6)) * 1.4;
      }
    }
  }

  // --- render loop, only while it is worth drawing ---
  let frame = 0;
  let focus = initial.active ?? 0;
  let goal = focus;
  let turned = 0;
  let visible = true;
  const started = performance.now();
  function draw() {
    frame = 0;
    target.lerp(pointer, options.still ? 1 : 0.06);
    layout((performance.now() - started) / 1000);
    renderer.render(scene, camera);
    if (!options.still && visible && document.visibilityState === "visible") frame = requestAnimationFrame(draw);
  }
  function wake() {
    if (!frame) frame = requestAnimationFrame(draw);
  }

  function resize() {
    const { clientWidth: w, clientHeight: h } = canvas;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    fitCamera();
    camera.updateProjectionMatrix();
    wake();
  }
  const sizer = new ResizeObserver(resize);
  sizer.observe(canvas);
  const seen = new IntersectionObserver(([entry]) => {
    visible = Boolean(entry?.isIntersecting);
    if (visible) wake();
  });
  seen.observe(canvas);
  const onVisibility = () => document.visibilityState === "visible" && wake();
  document.addEventListener("visibilitychange", onVisibility);

  // --- pointer: parallax everywhere, hover and pick in the gallery ---
  const ray = new THREE.Raycaster();
  function pick(event: PointerEvent) {
    const r = canvas.getBoundingClientRect();
    const ndc = new THREE.Vector2(((event.clientX - r.left) / r.width) * 2 - 1, -((event.clientY - r.top) / r.height) * 2 + 1);
    ray.setFromCamera(ndc, camera);
    const hit = ray.intersectObjects(sheets, false)[0];
    return hit ? sheets.indexOf(hit.object as THREE.Mesh) : -1;
  }
  const onMove = (event: PointerEvent) => {
    if (drag) {
      drag.moved = Math.max(drag.moved, Math.abs(event.clientX - drag.x));
      if (drag.moved > 6) { goal = drag.goal - (event.clientX - drag.x) / 170; turn(); }
      return;
    }
    if (options.still) return; // reduced motion: the scene does not follow the pointer
    const r = canvas.getBoundingClientRect();
    pointer.set(((event.clientX - r.left) / r.width) * 2 - 1, -(((event.clientY - r.top) / r.height) * 2 - 1));
    if (options.mode === "gallery") {
      hovered = pick(event);
      canvas.style.cursor = hovered >= 0 ? "pointer" : "grab";
    }
    wake();
  };
  const onLeave = () => { pointer.set(0, 0); hovered = -1; wake(); };
  const onClick = (event: PointerEvent) => {
    if (options.mode === "stack" && sheets.length > 1) { turned = (turned + 1) % sheets.length; wake(); return; }
    if (options.mode !== "gallery") return;
    const i = pick(event);
    if (i >= 0 && !spun) options.onPick?.(i); // the click that ends a spin opens nothing
  };

  // spin the ring: drag it, or scroll sideways (a mouse wheel with Shift). Up and down still scrolls the page.
  let drag: { x: number; goal: number; moved: number } | null = null;
  let spun = false;
  let settle: ReturnType<typeof setTimeout> | undefined;
  const turn = () => {
    if (sheets.length) options.onTurn?.(wrap(goal, sheets.length));
    wake();
  };
  const onDown = (event: PointerEvent) => {
    spun = false;
    if (options.mode !== "gallery" || event.button) return;
    drag = { x: event.clientX, goal, moved: 0 };
    canvas.setPointerCapture(event.pointerId);
    canvas.style.cursor = "grabbing";
  };
  const onUp = () => {
    if (!drag) return;
    spun = drag.moved > 6;
    drag = null;
    canvas.style.cursor = "grab";
    if (spun) { goal = Math.round(goal); turn(); }
  };
  const onWheel = (event: WheelEvent) => {
    const sideways = event.shiftKey ? event.deltaX || event.deltaY : Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : 0;
    if (options.mode !== "gallery" || !sideways) return;
    event.preventDefault(); // or the browser takes a sideways swipe as "go back"
    goal += sideways / 260;
    turn();
    clearTimeout(settle);
    settle = setTimeout(() => { goal = Math.round(goal); turn(); }, 160);
  };
  canvas.addEventListener("pointermove", onMove);
  canvas.addEventListener("pointerleave", onLeave);
  canvas.addEventListener("click", onClick as EventListener);
  canvas.addEventListener("pointerdown", onDown);
  canvas.addEventListener("pointerup", onUp);
  canvas.addEventListener("pointercancel", onUp);
  canvas.addEventListener("wheel", onWheel, { passive: false });

  const onTheme = () => { applyTheme(); wake(); };
  window.addEventListener("prove:theme", onTheme);

  build();
  resize();

  return {
    update(next: SceneOptions) {
      const rebuild = next.mode !== options.mode || next.pages.join("|") !== options.pages.join("|") || next.step !== options.step;
      // a paper chosen by button or click: go there the short way round
      if (next.mode === "gallery" && next.active !== options.active && !drag && wrap(goal, next.pages.length || 1) !== next.active)
        goal = Math.round(goal) + around(next.active ?? 0, Math.round(goal), next.pages.length || 1);
      options = next;
      if (rebuild) build();
      else wake();
    },
    dispose() {
      cancelAnimationFrame(frame);
      sizer.disconnect();
      seen.disconnect();
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("prove:theme", onTheme);
      canvas.removeEventListener("pointermove", onMove);
      canvas.removeEventListener("pointerleave", onLeave);
      canvas.removeEventListener("click", onClick as EventListener);
      canvas.removeEventListener("pointerdown", onDown);
      canvas.removeEventListener("pointerup", onUp);
      canvas.removeEventListener("pointercancel", onUp);
      canvas.removeEventListener("wheel", onWheel);
      clearTimeout(settle);
      clear();
      for (const t of textures.values()) t.dispose();
      renderer.dispose();
    },
  };
}

export { INK };
