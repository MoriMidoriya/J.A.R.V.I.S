/** Energy effects of the reactor (scene.ts owns them and decides when they run; the `energy` effect switch):
 *
 *   Vortex   thinking   particles spiral in from beyond the rim, out of the third dimension into the plane, and
 *                       are swallowed by the core
 *   Bolts    speaking   short electric arcs — across the gaps between the four brackets, and from the core out to
 *                       the inner rings — struck by the peaks of his voice
 *   Ripples  speaking   a thin ring leaves the core with every syllable and fades on its way out;
 *            listening  the same rings run inwards with your voice;  wake / landing: one bright ring
 *
 *  Everything is additive light, like the rest of the scene, and costs next to nothing: the particles are animated
 *  entirely in the vertex shader, the arcs are a few dozen triangles rebuilt per frame. */

import * as THREE from "three";

const TAU = Math.PI * 2;
const ADD = { transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending } as const;

// ------------------------------------------------------------------------------------------------ vortex
const VORTEX_GLSL = /* glsl */ `
  uniform float uTime; uniform float uLevel; uniform float uPx; uniform float uDensity;
  attribute vec4 aSeed;   // angle, swirl, speed, height — all 0..1
  attribute float aEnd;   // streaks: 0 = head, 1 = tail (points: always 0)
  varying float vA; varying float vHot;
  vec3 path(float life) {
    float k = pow(life, 1.7);                                   // slow at the rim, fast into the core
    float r = mix(2.75, 0.10, k);
    float ang = aSeed.x * 6.2831853 + k * (2.6 + 2.4 * aSeed.y);  // the swirl tightens on the way in
    float z = (aSeed.w - 0.5) * 2.4 * (1.0 - k) * (1.0 - k);     // from a shell around the reactor into its plane
    return vec3(cos(ang) * r, sin(ang) * r, z);
  }
  void main() {
    float life = fract(uTime * (0.22 + 0.30 * aSeed.z) + aSeed.x * 13.7 + aSeed.w * 3.1);
    float l = clamp(life - aEnd * 0.075 * (0.4 + life), 0.0, 1.0);
    float fade = smoothstep(0.02, 0.2, life) * (1.0 - smoothstep(0.93, 1.0, life));
    // uLevel squared: brightness is perceived roughly as its square root, so this fades evenly to the eye
    // a small reactor shows only a share of the particles (uDensity), or it would drown in them
    vA = fade * uLevel * uLevel * (0.2 + 0.8 * life) * (1.0 - 0.85 * aEnd) * step(fract(aSeed.x * 91.7 + aSeed.w * 7.3), uDensity);
    vHot = smoothstep(0.55, 1.0, life);
    vec4 mv = modelViewMatrix * vec4(path(l), 1.0);
    gl_Position = projectionMatrix * mv;
    gl_PointSize = max(1.5, uPx * (0.014 + 0.03 * life) / -mv.z);
  }`;
const VORTEX_POINT_FRAG = /* glsl */ `
  uniform vec3 uColor; varying float vA; varying float vHot;
  void main() {
    float d = length(gl_PointCoord - 0.5) * 2.0;
    gl_FragColor = vec4(mix(uColor, vec3(1.0), vHot * 0.6) * 1.5, smoothstep(1.0, 0.15, d) * vA);
  }`;
const VORTEX_LINE_FRAG = /* glsl */ `
  uniform vec3 uColor; varying float vA; varying float vHot;
  void main() { gl_FragColor = vec4(mix(uColor, vec3(1.0), vHot * 0.5), vA); }`;

export class Vortex {
  readonly group = new THREE.Group();
  private uniforms = { uTime: { value: 0 }, uLevel: { value: 0 }, uPx: { value: 400 }, uDensity: { value: 1 }, uColor: { value: new THREE.Color() } };
  private level = 0;

  constructor(count = 280) {
    const seed = new Float32Array(count * 4).map(() => Math.random());
    const pts = new THREE.BufferGeometry();
    pts.setAttribute("position", new THREE.Float32BufferAttribute(new Float32Array(count * 3), 3)); // unused: the shader places them
    pts.setAttribute("aSeed", new THREE.Float32BufferAttribute(seed, 4));
    pts.setAttribute("aEnd", new THREE.Float32BufferAttribute(new Float32Array(count), 1));
    const seed2 = new Float32Array(count * 8);
    const end = new Float32Array(count * 2);
    for (let i = 0; i < count; i++) {
      seed2.set(seed.subarray(i * 4, i * 4 + 4), i * 8);
      seed2.set(seed.subarray(i * 4, i * 4 + 4), i * 8 + 4);
      end[i * 2 + 1] = 1;
    }
    const lines = new THREE.BufferGeometry();
    lines.setAttribute("position", new THREE.Float32BufferAttribute(new Float32Array(count * 6), 3));
    lines.setAttribute("aSeed", new THREE.Float32BufferAttribute(seed2, 4));
    lines.setAttribute("aEnd", new THREE.Float32BufferAttribute(end, 1));
    const mat = (frag: string) => new THREE.ShaderMaterial({ vertexShader: VORTEX_GLSL, fragmentShader: frag, uniforms: this.uniforms, ...ADD });
    const p = new THREE.Points(pts, mat(VORTEX_POINT_FRAG));
    const l = new THREE.LineSegments(lines, mat(VORTEX_LINE_FRAG));
    p.frustumCulled = l.frustumCulled = false; // their real positions exist only in the shader
    this.group.add(l, p);
    this.group.visible = false;
  }

  /** `target` 0..1 = how hard it is pulling; `px` = drawing-buffer pixels per world unit at distance 1; `density` 0..1 =
   *  the share of the particles to show (fewer on a small reactor). */
  update(dt: number, t: number, target: number, color: THREE.Color, px: number, density: number): void {
    this.level += (target - this.level) * (1 - Math.exp(-dt * (target > this.level ? 3.5 : 3.0)));
    this.group.visible = this.level > 0.01;
    if (!this.group.visible) return;
    this.uniforms.uTime.value = t;
    this.uniforms.uLevel.value = this.level;
    this.uniforms.uPx.value = px;
    this.uniforms.uDensity.value = density;
    this.uniforms.uColor.value.copy(color);
  }
}

// ------------------------------------------------------------------------------------------------ bolts
const BOLT_VERT = /* glsl */ `attribute float aAlpha; varying float vA; void main() { vA = aAlpha; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;
const BOLT_FRAG = /* glsl */ `uniform vec3 uColor; varying float vA; void main() { gl_FragColor = vec4(uColor * 1.6 + vec3(0.55), vA); }`;
const BOLT_PTS = 16;

/** One place an arc can strike, in polar coordinates of the mesh's plane: from (r0, a0) to (r1, a1). */
export type Gap = { r0: number; a0: number; r1: number; a1: number };
type Bolt = { gap: Gap; life: number; dur: number; jitter: number; off: Float32Array; lift: Float32Array; amp: number; width: number };

export class Bolts {
  readonly mesh: THREE.Mesh<THREE.BufferGeometry, THREE.ShaderMaterial>;
  private bolts: Bolt[] = [];
  private pos: Float32Array;
  private alpha: Float32Array;
  private cool = 0;

  /** `gaps()` returns where the next arc strikes (it is asked for every new arc); `slots` arcs can burn at once. */
  constructor(private gaps: () => Gap, slots: number, private rate: number, private amp: number, private width: number) {
    const verts = slots * BOLT_PTS * 2;
    this.pos = new Float32Array(verts * 3);
    this.alpha = new Float32Array(verts);
    const idx: number[] = [];
    for (let s = 0; s < slots; s++) {
      for (let i = 0; i < BOLT_PTS - 1; i++) {
        const a = (s * BOLT_PTS + i) * 2;
        idx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
      }
      this.bolts.push({ gap: { r0: 0, a0: 0, r1: 0, a1: 0 }, life: 0, dur: 0, jitter: 0, off: new Float32Array(BOLT_PTS), lift: new Float32Array(BOLT_PTS), amp: 0, width: 0 });
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(this.pos, 3).setUsage(THREE.DynamicDrawUsage));
    g.setAttribute("aAlpha", new THREE.BufferAttribute(this.alpha, 1).setUsage(THREE.DynamicDrawUsage));
    g.setIndex(idx);
    this.mesh = new THREE.Mesh(g, new THREE.ShaderMaterial({ vertexShader: BOLT_VERT, fragmentShader: BOLT_FRAG, uniforms: { uColor: { value: new THREE.Color() } }, side: THREE.DoubleSide, ...ADD }));
    this.mesh.frustumCulled = false;
    this.mesh.visible = false;
  }

  /** `level` 0..1 = how loud he is right now: louder strikes more often and brighter. */
  update(dt: number, level: number, color: THREE.Color): void {
    this.cool -= dt;
    if (level > 0.16 && this.cool <= 0 && Math.random() < level * dt * this.rate) {
      const free = this.bolts.find((b) => b.life <= 0);
      if (free) {
        free.gap = this.gaps();
        free.dur = free.life = 0.09 + Math.random() * 0.14;
        free.jitter = 0;
        free.amp = this.amp * (0.6 + 0.8 * Math.random());
        free.width = this.width * (0.7 + 0.6 * level);
        this.cool = 0.04;
      }
    }
    let any = false;
    for (let s = 0; s < this.bolts.length; s++) {
      const b = this.bolts[s];
      const base = s * BOLT_PTS * 2;
      if (b.life <= 0) {
        if (this.alpha[base] !== 0 || this.alpha[base + BOLT_PTS] !== 0) this.alpha.fill(0, base, base + BOLT_PTS * 2);
        continue;
      }
      any = true;
      b.life -= dt;
      b.jitter -= dt;
      if (b.jitter <= 0) {
        // a new shape every ~45 ms: that is what makes it read as electricity
        b.jitter = 0.035 + Math.random() * 0.03;
        // a few large kinks (interpolated between five random control values) plus fine jitter on every point
        const kink = [0, 1, 2, 3, 4].map(() => (Math.random() - 0.5) * 2);
        const kinkZ = [0, 1, 2, 3, 4].map(() => (Math.random() - 0.5) * 2);
        for (let i = 0; i < BOLT_PTS; i++) {
          const x = (i / (BOLT_PTS - 1)) * 4;
          const k = Math.min(3, Math.floor(x));
          const f = x - k;
          b.off[i] = kink[k] * (1 - f) + kink[k + 1] * f + (Math.random() - 0.5) * 0.7;
          b.lift[i] = kinkZ[k] * (1 - f) + kinkZ[k + 1] * f;
        }
      }
      const glow = Math.min(1, b.life / b.dur + 0.25) * (0.55 + 0.45 * Math.random()) * Math.min(1, 0.5 + level);
      const { r0, a0, r1, a1 } = b.gap;
      for (let i = 0; i < BOLT_PTS; i++) {
        const u = i / (BOLT_PTS - 1);
        const env = Math.sin(Math.PI * u); // pinned at both ends
        const r = r0 + (r1 - r0) * u;
        const a = a0 + (a1 - a0) * u;
        // tangent of the undisturbed path (polar → cartesian), and its normal in the plane
        const dr = r1 - r0;
        const da = a1 - a0;
        let tx = dr * Math.cos(a) - r * da * Math.sin(a);
        let ty = dr * Math.sin(a) + r * da * Math.cos(a);
        const tl = Math.hypot(tx, ty) || 1;
        tx /= tl;
        ty /= tl;
        const nx = -ty;
        const ny = tx;
        const d = b.off[i] * b.amp * env;
        const x = Math.cos(a) * r + nx * d;
        const y = Math.sin(a) * r + ny * d;
        const z = b.lift[i] * b.amp * 0.7 * env;
        const w = b.width * (0.35 + 0.65 * env) * 0.5;
        const v = (base + i * 2) * 3;
        this.pos[v] = x + nx * w;
        this.pos[v + 1] = y + ny * w;
        this.pos[v + 2] = z;
        this.pos[v + 3] = x - nx * w;
        this.pos[v + 4] = y - ny * w;
        this.pos[v + 5] = z;
        this.alpha[base + i * 2] = this.alpha[base + i * 2 + 1] = glow * (0.5 + 0.5 * env);
      }
    }
    this.mesh.visible = any;
    if (!any) return;
    this.mesh.material.uniforms.uColor.value.copy(color);
    this.mesh.geometry.attributes.position.needsUpdate = true;
    this.mesh.geometry.attributes.aAlpha.needsUpdate = true;
  }
}

// ------------------------------------------------------------------------------------------------ ripples
type Ring = { line: THREE.LineLoop<THREE.BufferGeometry, THREE.LineBasicMaterial>; t: number; dur: number; from: number; to: number; amp: number };

export class Ripples {
  readonly group = new THREE.Group();
  private rings: Ring[] = [];

  constructor(count = 6) {
    const pts: number[] = [];
    for (let i = 0; i < 128; i++) pts.push(Math.cos((i / 128) * TAU), Math.sin((i / 128) * TAU), 0);
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
    for (let i = 0; i < count; i++) {
      const line = new THREE.LineLoop(geo, new THREE.LineBasicMaterial({ transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, depthTest: false, fog: false }));
      line.visible = false;
      this.group.add(line);
      this.rings.push({ line, t: 0, dur: 0, from: 0, to: 0, amp: 0 });
    }
  }

  /** A ring travels from radius `from` to `to` (world units) in `dur` seconds, starting at brightness `amp`. */
  spawn(from: number, to: number, dur: number, amp: number): void {
    const r = this.rings.find((x) => !x.line.visible) ?? this.rings.reduce((a, b) => (a.t / a.dur > b.t / b.dur ? a : b));
    Object.assign(r, { t: 0, dur, from, to, amp });
    r.line.visible = true;
  }

  update(dt: number, color: THREE.Color): void {
    for (const r of this.rings) {
      if (!r.line.visible) continue;
      r.t += dt;
      const p = r.t / r.dur;
      if (p >= 1) {
        r.line.visible = false;
        continue;
      }
      const e = 1 - (1 - p) * (1 - p); // fast off the mark, easing out
      r.line.scale.setScalar(r.from + (r.to - r.from) * e);
      r.line.material.opacity = r.amp * Math.pow(1 - p, 1.5);
      r.line.material.color.copy(color).multiplyScalar(1.5);
    }
  }
}
