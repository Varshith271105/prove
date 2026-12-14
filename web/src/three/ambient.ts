import * as THREE from "three";

/** A few pages and note scraps at the edges of the screen, turning slowly; they lean with the pointer and rise as you
 * scroll. One still frame under reduced motion; no frames while the tab is hidden. */
export function startAmbient(canvas: HTMLCanvasElement): () => void {
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 60);
  camera.position.z = 12;

  const page = document.createElement("canvas");
  page.width = 256;
  page.height = 332;
  const g = page.getContext("2d")!;
  g.fillStyle = "#fbfaf6";
  g.fillRect(0, 0, 256, 332);
  g.fillStyle = "#07093a";
  g.fillRect(48, 28, 160, 12);
  g.globalAlpha = 0.45;
  for (let y = 70; y < 305; y += 13) g.fillRect(28, y, 200 - ((y * 7) % 60), 4);
  g.globalAlpha = 1;
  g.strokeStyle = "#ff5a47";
  g.lineWidth = 3;
  g.beginPath();
  g.ellipse(120, 162, 86, 17, -0.04, 0, Math.PI * 2);
  g.stroke();
  const map = new THREE.CanvasTexture(page);
  map.colorSpace = THREE.SRGBColorSpace;

  const geometry = new THREE.PlaneGeometry(1, 1.3);
  const material = new THREE.MeshBasicMaterial({ map, side: THREE.DoubleSide, transparent: true, opacity: 0.45 });
  // fixed places (no randomness): left and right edges, at different depths
  const sheets = Array.from({ length: 12 }, (_, i) => {
    const mesh = new THREE.Mesh(geometry, material);
    mesh.userData = { side: i % 2 ? 1 : -1, y: ((i * 5) % 12) / 12 - 0.5, z: -((i * 7) % 10), scale: 0.6 + ((i * 3) % 5) * 0.14 };
    scene.add(mesh);
    return mesh;
  });

  const pointer = new THREE.Vector2();
  const move = (e: PointerEvent) => pointer.set(e.clientX / innerWidth - 0.5, e.clientY / innerHeight - 0.5);
  let half = 6;
  const draw = (time = 0) => {
    const t = still ? 0 : time / 1000;
    camera.position.x += (pointer.x * 1.2 - camera.position.x) * 0.03;
    camera.position.y += (-pointer.y * 0.8 - camera.position.y) * 0.03;
    camera.lookAt(0, 0, -3);
    sheets.forEach((s, i) => {
      const u = s.userData as { side: number; y: number; z: number; scale: number };
      const depth = 1 - u.z / 14;
      const rise = still ? 0 : scrollY * 0.0016 * (1 + (i % 3));
      const span = 11 * depth;
      const y = ((((u.y * span + rise + t * 0.09 + span / 2) % span) + span) % span) - span / 2;
      s.position.set(u.side * half * depth * ((i % 3 ? 0.95 : 0.4) + Math.sin(t * 0.11 + i) * 0.06), y, u.z);
      s.rotation.set(Math.sin(t * 0.17 + i) * 0.5, t * 0.09 * u.side + i, Math.sin(t * 0.13 + i * 2) * 0.25);
      s.scale.setScalar(u.scale);
    });
    renderer.render(scene, camera);
  };
  const resize = () => {
    renderer.setSize(innerWidth, innerHeight, false);
    camera.aspect = innerWidth / innerHeight;
    camera.updateProjectionMatrix();
    half = Math.tan((17 * Math.PI) / 180) * 12 * camera.aspect;
    draw();
  };
  addEventListener("resize", resize);
  addEventListener("pointermove", move);
  resize();
  if (!still) renderer.setAnimationLoop(draw); // the browser stops calling it in a hidden tab
  return () => {
    renderer.setAnimationLoop(null);
    removeEventListener("resize", resize);
    removeEventListener("pointermove", move);
    geometry.dispose();
    material.dispose();
    map.dispose();
    renderer.dispose();
  };
}
