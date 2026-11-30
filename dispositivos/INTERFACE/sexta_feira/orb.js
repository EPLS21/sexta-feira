// Núcleo da Sexta-Feira: orbe de partículas em canvas 2D.
// Animação por tempo real (dt), então acompanha a taxa do monitor (60, 90, 120, 144 Hz…).
// Sem shadowBlur nem filtros: só arcos com mistura aditiva, barato para a GPU.

const PALETTE = {
  idle: [255, 162, 74], listening: [139, 123, 255], thinking: [255, 200, 120],
  ok: [79, 224, 160], bad: [255, 93, 122], offline: [110, 108, 130],
};
const RINGS = [
  { n: 54, r: 0.42, speed: 0.22, size: 1.5 },
  { n: 84, r: 0.64, speed: -0.14, size: 1.7 },
  { n: 120, r: 0.86, speed: 0.09, size: 1.9 },
];

export class Orb {
  constructor(canvas, { reduced = false } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d", { alpha: true });   // "desynchronized" deixa o fundo preto no Android
    this.reduced = reduced;
    this.state = "idle";
    this.color = [...PALETTE.idle];
    this.energy = 0.15;       // 0..1: quanto o orbe "vibra"
    this.targetEnergy = 0.15;
    this.flash = 0;
    this.t = 0;
    this.fps = 0;
    this.frameMs = 0;
    this.last = performance.now();
    this.particles = RINGS.flatMap((ring, ri) =>
      Array.from({ length: ring.n }, (_, i) => ({
        ring: ri, a: (i / ring.n) * Math.PI * 2 + ri * 0.7,
        phase: Math.random() * Math.PI * 2, wob: 0.5 + Math.random(),
      })));
    this.resize = this.resize.bind(this);
    this.frame = this.frame.bind(this);
    new ResizeObserver(this.resize).observe(canvas);
    this.resize();
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) { this.last = performance.now(); this.raf = requestAnimationFrame(this.frame); }
    });
    this.raf = requestAnimationFrame(this.frame);
  }

  resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const { width, height } = this.canvas.getBoundingClientRect();
    this.w = Math.max(1, width); this.h = Math.max(1, height);
    this.canvas.width = Math.round(this.w * dpr);
    this.canvas.height = Math.round(this.h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  setState(state) {
    if (!(state in PALETTE)) return;
    this.state = state;
    this.targetEnergy = { idle: 0.15, listening: 0.75, thinking: 0.55, ok: 0.35, bad: 0.45, offline: 0.05 }[state];
    if (state === "ok" || state === "bad") this.flash = 1;
  }

  voice(level) { this.targetEnergy = Math.max(this.targetEnergy, Math.min(1, level)); }

  frame(now) {
    if (document.hidden) return;            // pausa: não gasta GPU com a janela escondida
    const start = performance.now();
    const dt = Math.min(0.05, (now - this.last) / 1000);
    if (dt > 0) this.fps = this.fps ? this.fps * 0.93 + (1 / dt) * 0.07 : 1 / dt;
    this.last = now;
    this.t += dt * (this.reduced ? 0.25 : 1);
    const k = 1 - Math.exp(-dt * 4);        // aproximação suave, independente do fps
    const target = PALETTE[this.state];
    for (let i = 0; i < 3; i++) this.color[i] += (target[i] - this.color[i]) * k;
    this.energy += (this.targetEnergy - this.energy) * k;
    if (this.state === "listening") this.targetEnergy = 0.55 + 0.25 * Math.sin(this.t * 7.1) * Math.sin(this.t * 2.3);
    this.flash = Math.max(0, this.flash - dt * 1.6);
    this.draw();
    this.frameMs = this.frameMs * 0.9 + (performance.now() - start) * 0.1;
    this.raf = requestAnimationFrame(this.frame);
  }

  draw() {
    const { ctx, w, h, t, energy } = this;
    const [r, g, b] = this.color.map((c) => Math.round(c));
    const R = Math.min(w, h) * 0.46;
    const cx = w / 2, cy = h / 2;
    ctx.clearRect(0, 0, w, h);

    // halo central
    const breath = 1 + 0.04 * Math.sin(t * 1.6) + energy * 0.06 + this.flash * 0.12;
    const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 0.62 * breath);
    halo.addColorStop(0, `rgba(${r},${g},${b},${0.55 + this.flash * 0.3})`);
    halo.addColorStop(0.45, `rgba(${r},${g},${b},0.16)`);
    halo.addColorStop(1, `rgba(${r},${g},${b},0)`);
    ctx.fillStyle = halo;
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.62 * breath, 0, Math.PI * 2); ctx.fill();

    // partículas
    ctx.globalCompositeOperation = "lighter";
    const spin = this.state === "thinking" ? 3.2 : 1;
    for (const p of this.particles) {
      const ring = RINGS[p.ring];
      const a = p.a + t * ring.speed * spin;
      const wave = Math.sin(a * 3 + t * 2.2 + p.phase) * energy * 0.09 * p.wob
        + Math.sin(t * 1.3 + p.phase) * 0.012;
      const rad = R * ring.r * (1 + wave);
      const x = cx + Math.cos(a) * rad, y = cy + Math.sin(a) * rad;
      const alpha = 0.35 + 0.45 * (0.5 + 0.5 * Math.sin(t * 2 + p.phase)) + this.flash * 0.3;
      ctx.fillStyle = `rgba(${r},${g},${b},${Math.min(1, alpha)})`;
      ctx.beginPath(); ctx.arc(x, y, ring.size * (1 + energy * 0.6), 0, Math.PI * 2); ctx.fill();
    }
    // arco externo de "varredura"
    ctx.strokeStyle = `rgba(${r},${g},${b},0.55)`;
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    const sweep = t * (0.6 + energy);
    ctx.arc(cx, cy, R * 0.98, sweep, sweep + 0.9 + energy * 1.2);
    ctx.stroke();
    ctx.globalCompositeOperation = "source-over";
  }
}
