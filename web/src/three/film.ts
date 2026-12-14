/** The home screen's film: scrolling drafts a paper, from scattered notes to proofed pages. Landing.tsx holds the words. */
import * as THREE from "three";

const BLUE = "#1f2fd0", INK = "#07093a", PAPER = "#fbfaf6", RED = "#ff5a47";
const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---------- helpers ----------
const clamp = (x: number) => Math.min(1, Math.max(0, x));
const span = (p: number, a: number, b: number) => clamp((p - a) / (b - a));
const smooth = (x: number) => x * x * (3 - 2 * x);
const out = (x: number) => 1 - Math.pow(1 - x, 4);
let seed = 7;
const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;

function paint(w: number, h: number, draw: (g: CanvasRenderingContext2D) => void) {
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const g = canvas.getContext("2d")!;
  draw(g);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 8;
  return { texture, g };
}

// ---------- the page, redrawn as the story advances ----------
const PW = 1024, PH = 1325;
const LINES = Array.from({ length: 62 }, () => 0.72 + random() * 0.28);
function drawPage(g: CanvasRenderingContext2D, p: number) {
  const outline = span(p, 0.14, 0.3), cite = span(p, 0.34, 0.48), write = span(p, 0.5, 0.66), mark = span(p, 0.68, 0.8);
  g.fillStyle = PAPER;
  g.fillRect(0, 0, PW, PH);
  g.textBaseline = "alphabetic";
  g.fillStyle = INK;
  g.textAlign = "center";
  g.font = "700 46px Georgia, serif";
  const title = ["Test-time adaptation for segmentation", "under shifting weather"];
  const letters = Math.floor(span(p, 0.14, 0.24) * title.join("").length);
  let used = 0;
  title.forEach((text, i) => {
    g.fillText(text.slice(0, Math.max(0, letters - used)), PW / 2, 120 + i * 56);
    used += text.length;
  });
  g.globalAlpha = outline;
  g.font = "26px Georgia, serif";
  g.fillText("Your name · Your institution", PW / 2, 232);
  g.globalAlpha = 1;
  g.textAlign = "left";

  const columns = [78, 536];
  const heads: Record<number, string> = { 0: "Abstract", 11: "1  Introduction", 31: "2  Method", 50: "3  Results" };
  LINES.forEach((length, i) => {
    const col = i < 31 ? 0 : 1;
    const y = 320 + (i % 31) * 30;
    const x = columns[col]!;
    const head = heads[i];
    if (head) {
      g.globalAlpha = span(outline, i / 80, i / 80 + 0.3);
      g.font = "700 25px Georgia, serif";
      g.fillStyle = INK;
      g.fillText(head, x, y + 6);
      g.globalAlpha = 1;
      return;
    }
    if (col === 1 && i >= 36 && i < 46) return; // the figure sits here
    const show = span(outline, i / 90, i / 90 + 0.3);
    const done = span(write, i / 70, i / 70 + 0.1);
    const width = 410 * length;
    g.fillStyle = "#cfd3f7"; // planned
    g.fillRect(x + width * done, y - 9, width * Math.max(0, show - done), 10);
    g.fillStyle = INK; // written: words
    g.globalAlpha = 0.82;
    let wx = x;
    let k = i * 13;
    while (wx < x + width * done) {
      const word = 22 + ((k * 37) % 62);
      g.fillRect(wx, y - 9, Math.min(word, x + width * done - wx), 8);
      wx += word + 9;
      k++;
    }
    g.globalAlpha = 1;
  });

  // citations appear where the threads land
  g.font = "700 24px Georgia, serif";
  CITES.forEach(([x, y], i) => {
    if (cite < (i + 1) / CITES.length) return;
    g.fillStyle = PAPER;
    g.fillRect(x - 4, y - 22, 52, 28);
    g.fillStyle = BLUE;
    g.fillText(`[${i + 1}]`, x, y);
  });

  // the figure draws itself
  const figure = span(p, 0.54, 0.68);
  g.globalAlpha = outline;
  g.strokeStyle = INK;
  g.lineWidth = 2;
  g.strokeRect(536, 460, 410, 270);
  g.globalAlpha = 1;
  [0.42, 0.55, 0.5, 0.71, 0.88].forEach((v, i) => {
    const h = 220 * v * out(span(figure, i * 0.1, i * 0.1 + 0.6));
    g.fillStyle = i === 4 ? BLUE : "#aab1f2";
    g.fillRect(568 + i * 76, 712 - h, 46, h);
  });

  // the red pencil
  g.strokeStyle = RED;
  g.fillStyle = RED;
  g.lineWidth = 5;
  g.lineCap = "round";
  const circle = span(mark, 0, 0.4);
  if (circle > 0) {
    g.beginPath();
    g.ellipse(283, 735, 232, 52, -0.03, -2.6, -2.6 + circle * Math.PI * 2.15);
    g.stroke();
  }
  const strike = span(mark, 0.35, 0.6);
  if (strike > 0) {
    g.beginPath();
    g.moveTo(80, 915);
    g.lineTo(80 + 380 * strike, 909);
    g.stroke();
  }
  g.font = "italic 34px 'Segoe Script', 'Bradley Hand', cursive";
  const note = "which baseline?";
  g.fillText(note.slice(0, Math.floor(span(mark, 0.45, 0.9) * note.length)), 150, 805);
}
const CITES: [number, number][] = [[380, 440], [200, 710], [420, 1010], [700, 830], [850, 1040], [640, 1190]];

export function startFilm(canvas: HTMLCanvasElement, chapters: HTMLElement[], bars: HTMLElement[]): () => void {
  seed = 7;
  // ---------- stage ----------
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(BLUE);
  scene.fog = new THREE.Fog(BLUE, 11, 26);
  const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 60);
  scene.add(new THREE.AmbientLight(0xffffff, 2.2));
  const sun = new THREE.DirectionalLight(0xffffff, 1.3);
  sun.position.set(-3, 5, 7);
  sun.castShadow = true;
  sun.shadow.mapSize.set(1024, 1024);
  Object.assign(sun.shadow.camera, { left: -9, right: 9, top: 9, bottom: -9 });
  scene.add(sun);

  // the drafting table: a blueprint grid behind everything, which catches the shadows
  const grid = paint(256, 256, (g) => {
    g.fillStyle = BLUE;
    g.fillRect(0, 0, 256, 256);
    g.strokeStyle = "rgba(255,255,255,0.13)";
    g.lineWidth = 1.5;
    for (let i = 0; i <= 256; i += 64) {
      g.beginPath(); g.moveTo(i, 0); g.lineTo(i, 256); g.moveTo(0, i); g.lineTo(256, i); g.stroke();
    }
  }).texture;
  grid.wrapS = grid.wrapT = THREE.RepeatWrapping;
  grid.repeat.set(16, 16);
  const table = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), new THREE.MeshLambertMaterial({ map: grid }));
  table.position.z = -3.4;
  table.receiveShadow = true;
  scene.add(table);

  const sheetMaterial = (map: THREE.Texture) => new THREE.MeshLambertMaterial({ map, side: THREE.DoubleSide, emissive: 0x222222, emissiveMap: map });
  const W = 3.1, H = (W * PH) / PW;
  const page = paint(PW, PH, (g) => drawPage(g, 0));
  const hero = new THREE.Group();
  scene.add(hero);
  const sheet = new THREE.Mesh(new THREE.PlaneGeometry(W, H, 30, 30), sheetMaterial(page.texture));
  sheet.castShadow = true;
  hero.add(sheet);
  const flat = Float32Array.from(sheet.geometry.attributes.position!.array);

  // later pages that fan out at the end
  const others = [1, 2, 3, 4].map((n) => {
    const tex = paint(PW / 2, PH / 2, (g) => { g.scale(0.5, 0.5); seed = 100 + n; drawPage(g, 0.67); }).texture;
    const m = new THREE.Mesh(new THREE.PlaneGeometry(W, H), sheetMaterial(tex));
    m.castShadow = true;
    hero.add(m);
    return m;
  });

  // scraps of notes, scattered through the room
  const SCRAPS = ["loss ↓ after step 3??", "mIoU 61.2 → 68.9", "fig 2: fog vs rain", "why BatchNorm only?", "cite the TENT paper", "ablation TODO", "abstract: too long", "42 ms / frame",
    "compare w/ CoTTA", "deadline Friday!!", "α = 0.4 works best", "intro = problem first", "table 1 missing", "seed 0,1,2"];
  const scraps = SCRAPS.map((text, i) => {
    const tone = i % 5 === 2 ? "#ffd9d3" : i % 4 === 1 ? "#dfe2ff" : PAPER;
    const tex = paint(384, 288, (g) => {
      g.fillStyle = tone;
      g.fillRect(0, 0, 384, 288);
      g.strokeStyle = "rgba(31,47,208,0.18)";
      for (let y = 70; y < 288; y += 36) { g.beginPath(); g.moveTo(0, y); g.lineTo(384, y); g.stroke(); }
      g.fillStyle = INK;
      g.font = "32px 'Segoe Script', 'Bradley Hand', cursive";
      g.fillText(text, 24, 98, 340);
      g.strokeStyle = INK;
      g.lineWidth = 3;
      g.beginPath();
      g.moveTo(30, 230);
      for (let x = 30; x < 330; x += 30) g.lineTo(x, 230 - random() * 90);
      g.stroke();
    }).texture;
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1.15, 0.86), sheetMaterial(tex));
    mesh.castShadow = true;
    const a = (i / SCRAPS.length) * Math.PI * 2;
    mesh.userData = {
      from: new THREE.Vector3(Math.cos(a) * (1.7 + random() * 1.7), Math.sin(a) * (1.4 + random() * 1.3), -1.6 + random() * 2.8),
      spin: new THREE.Euler((random() - 0.5) * 1.1, (random() - 0.5) * 1.3, (random() - 0.5) * 1.2),
      delay: random() * 0.06,
    };
    scene.add(mesh);
    return mesh;
  });

  // reference cards with a thread to the sentence each one supports
  const REFS = ["Tent: entropy minimisation", "Continual test-time adaptation", "Cityscapes-C", "SegFormer", "Batch statistics", "ACDC: adverse conditions"];
  const refs = REFS.map((name, i) => {
    const tex = paint(384, 224, (g) => {
      g.fillStyle = PAPER;
      g.fillRect(0, 0, 384, 224);
      g.fillStyle = BLUE;
      g.font = "700 56px Georgia, serif";
      g.fillText(`[${i + 1}]`, 24, 72);
      g.fillStyle = INK;
      g.font = "600 27px Georgia, serif";
      g.fillText(name, 24, 130, 340);
      g.globalAlpha = 0.3;
      g.fillRect(24, 160, 300, 8);
      g.fillRect(24, 182, 220, 8);
    }).texture;
    const card = new THREE.Mesh(new THREE.PlaneGeometry(1.05, 0.61), sheetMaterial(tex));
    card.castShadow = true;
    const thread = new THREE.Line(new THREE.BufferGeometry().setFromPoints(Array.from({ length: 24 }, () => new THREE.Vector3())),
      new THREE.LineBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.8 }));
    thread.frustumCulled = false;
    scene.add(card, thread);
    return { card, thread };
  });

  // the stamp
  const stamp = new THREE.Mesh(new THREE.PlaneGeometry(1.25, 1.25), new THREE.MeshBasicMaterial({
    transparent: true,
    map: paint(512, 512, (g) => {
      g.strokeStyle = g.fillStyle = RED;
      g.lineWidth = 16;
      g.beginPath(); g.arc(256, 256, 230, 0, Math.PI * 2); g.stroke();
      g.lineWidth = 5;
      g.beginPath(); g.arc(256, 256, 196, 0, Math.PI * 2); g.stroke();
      g.textAlign = "center";
      g.font = "800 84px Georgia, serif";
      g.fillText("PROOFED", 256, 250);
      g.font = "600 40px Georgia, serif";
      g.fillText("read before you submit", 256, 318, 340);
    }).texture,
  }));
  hero.add(stamp);

  // ---------- loop ----------
  const pointer = new THREE.Vector2();
  const move = (e: PointerEvent) => pointer.set(e.clientX / innerWidth - 0.5, e.clientY / innerHeight - 0.5);
  addEventListener("pointermove", move);
  let narrow = false;
  function resize() {
    narrow = innerWidth < 800;
    renderer.setSize(innerWidth, innerHeight, false);
    camera.aspect = innerWidth / innerHeight;
    camera.updateProjectionMatrix();
  }
  addEventListener("resize", resize);
  resize();

  let p = 0;
  let drawn = -1;
  const target = new THREE.Vector3();
  function frame(time: number) {
    const t = still ? 0 : time / 1000;
    const scroll = clamp(scrollY / (document.documentElement.scrollHeight - innerHeight));
    p = still ? scroll : p + (scroll - p) * 0.07; // the film trails the scroll, so it glides

    const key = Math.round(p * 500) / 500;
    if (key !== drawn && key < 0.86) {
      drawPage(page.g, key);
      page.texture.needsUpdate = true;
      drawn = key;
    }

    const born = out(span(p, 0.06, 0.2));
    const fan = smooth(span(p, 0.86, 0.98));
    hero.position.set(narrow ? 0 : 1.75 - fan * 0.6, narrow ? 1.15 : 0.05, 0);
    hero.scale.setScalar((narrow ? 0.62 : 1) * (0.3 + 0.7 * born) * (1 - fan * 0.1));
    hero.visible = p > 0.055;
    hero.rotation.set(
      -0.06 + pointer.y * 0.12 + Math.sin(t * 0.5) * 0.015,
      -0.28 + pointer.x * 0.25 + smooth(span(p, 0.3, 0.5)) * 0.2 - smooth(span(p, 0.6, 0.72)) * 0.14,
      0.025 - 0.05 * fan,
    );

    // the sheet flexes like paper: most while it is forming, hardly at all once written
    const flex = still ? 0 : 0.05 + 0.4 * (1 - born) + 0.09 * Math.sin(Math.PI * span(p, 0.3, 0.56));
    const position = sheet.geometry.attributes.position!;
    for (let i = 0; i < position.count; i++) {
      const x = flat[i * 3]!, y = flat[i * 3 + 1]!;
      position.setZ(i, flex * (Math.sin(x * 1.7 + t * 1.2) * 0.35 + (x / W) ** 2 - 0.2 + Math.sin(y * 1.3 + t) * 0.15));
    }
    position.needsUpdate = true;
    sheet.geometry.computeVertexNormals();

    others.forEach((m, i) => {
      const n = i + 1;
      m.visible = p > 0.84;
      m.position.set(fan * n * 0.24, -fan * n * 0.07, -0.05 * n);
      m.rotation.z = -fan * n * 0.07;
    });
    sheet.position.x = -fan * 0.45;

    scraps.forEach((m, i) => {
      const u = m.userData as { from: THREE.Vector3; spin: THREE.Euler; delay: number };
      const pull = smooth(span(p, 0.03 + u.delay, 0.16 + u.delay));
      const spread = narrow ? 0.45 : 1;
      target.set(hero.position.x, hero.position.y, 0);
      m.position.set((narrow ? 0 : 1.6) + u.from.x * spread, (narrow ? 0.9 : 0) + u.from.y * spread + Math.sin(t * 0.7 + i) * 0.09, u.from.z).lerp(target, pull);
      m.rotation.set(u.spin.x * (1 - pull) + pointer.y * 0.2, u.spin.y * (1 - pull) + pointer.x * 0.3 + pull * 2.4, u.spin.z * (1 - pull) + Math.sin(t * 0.4 + i) * 0.05);
      m.scale.setScalar((narrow ? 0.7 : 1) * (1 - 0.9 * pull));
      m.visible = pull < 0.98;
    });

    hero.updateMatrixWorld();
    const leave = smooth(span(p, 0.5, 0.58));
    refs.forEach(({ card, thread }, i) => {
      const arrive = out(span(p, 0.3 + i * 0.022, 0.38 + i * 0.022));
      const side = i % 2 ? 1 : -1;
      const home = new THREE.Vector3(hero.position.x + side * (narrow ? 1.15 : 1.9), hero.position.y + (narrow ? 0.5 : 1) * (1.45 - Math.floor(i / 2) * 1.4), 0.5);
      card.position.copy(home).add(new THREE.Vector3(side * (1 - arrive) * 6, Math.sin(t + i) * 0.06, leave * -4));
      card.rotation.set(0, -side * 0.35 + (1 - arrive) * side * 2, side * 0.03);
      card.scale.setScalar((narrow ? 0.6 : 1) * (1 - leave));
      card.visible = arrive > 0.001 && leave < 0.99;
      const [cx, cy] = CITES[i]!;
      const end = hero.localToWorld(new THREE.Vector3((cx / PW - 0.5) * W, (0.5 - cy / PH) * H, 0.08));
      const mid = card.position.clone().lerp(end, 0.5).add(new THREE.Vector3(0, -0.35, 0.7));
      const curve = new THREE.QuadraticBezierCurve3(card.position, mid, end);
      const reach = span(arrive, 0.5, 1) * (1 - leave);
      const points = thread.geometry.attributes.position!;
      for (let k = 0; k < points.count; k++) {
        const v = curve.getPoint((k / (points.count - 1)) * reach);
        points.setXYZ(k, v.x, v.y, v.z);
      }
      points.needsUpdate = true;
      thread.visible = reach > 0.01;
    });

    const press = span(p, 0.8, 0.85);
    stamp.visible = press > 0;
    stamp.position.set(0.8 - fan * 0.45, -1.15, 0.1 + (1 - out(press)) * 2.5);
    stamp.rotation.z = 0.25 + (1 - press) * 0.8;

    chapters.forEach((el, i) => {
      // each chapter owns a stretch of the scroll; it fades through its edges
      const from = i === 0 ? -1 : [0.12, 0.31, 0.51, 0.69, 0.86][i - 1]!;
      const to = i === 5 ? 2 : [0.12, 0.31, 0.51, 0.69, 0.86][i]!;
      const show = clamp((p - from) / 0.035) * clamp((to - p) / 0.035);
      el.style.opacity = String(show);
      el.style.transform = `translateY(${narrow ? 0 : -50}%) translateY(${(1 - show) * (p < from + 0.05 ? 40 : -40)}px)`;
      bars[i]!.style.transform = `scaleX(${span(p, Math.max(from, 0), Math.min(to, 1))})`;
    });

    camera.position.set(pointer.x * 0.5, -pointer.y * 0.35, (narrow ? 9.6 : 9) - smooth(span(p, 0.62, 0.72)) * 0.7 + smooth(span(p, 0.84, 0.95)) * 0.9);
    camera.lookAt(0, 0, 0);
    renderer.render(scene, camera);
  }
  renderer.setAnimationLoop(frame);
  return () => {
    renderer.setAnimationLoop(null);
    removeEventListener("pointermove", move);
    removeEventListener("resize", resize);
    scene.traverse((o) => {
      if (!(o instanceof THREE.Mesh || o instanceof THREE.Line)) return;
      o.geometry.dispose();
      for (const m of [o.material].flat()) { (m as THREE.MeshBasicMaterial).map?.dispose(); m.dispose(); }
    });
    renderer.dispose();
  };
}
