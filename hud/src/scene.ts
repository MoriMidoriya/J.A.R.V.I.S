/** Three.js reactor scene — a stack of concentric instrument rings, read from the centre outwards:
 *
 *   core        animated plasma disc + white-hot centre dot + soft halo        (light pulse: mild, see below)
 *   sweep       radar wedge inside the inner ring (slow when idle, fast when listening/thinking)
 *   blocks      36 thick dashes, slow random flicker
 *   fine ticks  144 hairline ticks, counter-rotating
 *   data ring   160 tiny dashes that blink like a data stream (fast while thinking)
 *   gap ring    3 arcs with gaps
 *   BARS        96 radial bars whose LENGTH follows the spectrum of Jarvis' voice (24 bands, mirrored left/right,
 *               low frequencies at the bottom) — this is what "pulses" now, instead of the whole reactor flashing.
 *               While listening the same bars follow the microphone; while thinking two pulses chase around the ring.
 *   ruler       outer ring with 90 ticks
 *   brackets    4 thick arcs with glowing end caps (+ 4 thin ones counter-rotating) that expand ~5 % with the voice
 *   satellites  3 bright dots orbiting the ruler
 *
 *  Light level still pulses, but gently: bloom 0.33→0.55, halo 0.10→0.32, core brightness ×1→×1.6. Everything is
 *  additive glow on black, so the final ShaderPass turns brightness into alpha (transparent window, see D17).
 *
 *  Depth (the `depth` effect): the rings are not in one plane. They are layers of a shallow bowl — the core deepest,
 *  the brackets nearest — and the three outer rings are gimbals that tilt about slowly turning axes, while the whole
 *  reactor leans and its lean circles. How much of all that depends on the state (POSE): nearly square-on and still
 *  when it listens, tumbling when it thinks, spun up while booting. Square-on, every layer is drawn exactly as large as
 *  in the flat design, so switching the effect off gives back the classic reactor.
 *
 *  Energy (the `energy` effect, energy.ts): particles spiral into the core while he thinks; arcs strike between the
 *  brackets and out of the core and rings run outwards with his voice; rings run inwards with yours.
 *
 *  Public API: setState(), setSpeechLevel(), setMicLevel(), setSpectrum(), setVisible(), pulse(), land(), surge(),
 *  setFx(), setLean(), setPointer(), and for the mode-switch flight beginFlight() / setZoom() / setBank() / endFlight()
 *  / onFrame.
 *
 *  The canvas is always a square (CSS: the largest one that fits its grid cell, centred) — the reactor is a circle, so
 *  nothing is lost. Resizing is automatic and never shows an empty frame: the drawing buffer is re-rendered in the same
 *  task that resizes it (a ResizeObserver runs *after* that frame's requestAnimationFrame callbacks, so waiting for the
 *  next rAF used to paint one blank canvas — the reactor blinked whenever the layout changed).
 *
 *  Flying between layouts (transitions.ts): the reactor is never scaled as a bitmap. For the flight the canvas is pinned
 *  to the larger of its two sizes and the *scene* is zoomed inside it, so every frame is drawn natively — 1-px lines and
 *  the bloom keep their pixel size the whole way, and the picture is identical to the resting one at both ends (a CSS
 *  scale made the big render look thin and faint when shrunk, then pop to the small render on landing). The soft
 *  circular fade that keeps the bloom away from the canvas edge is part of the last shader pass for the same reason: it
 *  shrinks and grows with the reactor.
 */

import * as THREE from "three";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/examples/jsm/postprocessing/OutputPass.js";
import { ShaderPass } from "three/examples/jsm/postprocessing/ShaderPass.js";
import { Bolts, Ripples, Vortex, type Gap } from "./energy";
import type { JarvisState } from "./ws";

// ------------------------------------------------------------------------------------------------ shaders
/** UnrealBloomPass writes alpha = 1 everywhere; derive alpha from brightness instead (glow on black = coverage).
 *  The lower threshold (0.075, measured after the sRGB OutputPass) cuts the faint bloom haze that otherwise tints the
 *  whole canvas and shows up as a ghost square over the desktop. */
const ALPHA_FROM_LUMA = {
  uniforms: { tDiffuse: { value: null as THREE.Texture | null }, uZoom: { value: 1 } },
  vertexShader: /* glsl */ `varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
  fragmentShader: /* glsl */ `
    uniform sampler2D tDiffuse; uniform float uZoom; varying vec2 vUv;
    void main() {
      vec4 c = texture2D(tDiffuse, vUv);
      float m = max(c.r, max(c.g, c.b));
      float a = clamp(m, 0.0, 1.0) * smoothstep(0.075, 0.2, m);
      // circular fade: the bloom is gone before the edge of the (zoomed) reactor, so no square ever shows on the desktop
      float r = length(vUv - 0.5) * 2.0 / uZoom;
      a *= clamp((0.99 - r) / 0.17, 0.0, 1.0);
      gl_FragColor = vec4(m > 0.002 ? min(c.rgb / m, vec3(1.0)) : vec3(0.0), a);
    }`,
};

const NOISE_GLSL = /* glsl */ `
  float hash(vec3 p) { return fract(sin(dot(p, vec3(127.1, 311.7, 74.7))) * 43758.5453); }
  float noise(vec3 p) {
    vec3 i = floor(p); vec3 f = fract(p); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x), mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
               mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x), mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z);
  }`;

/** Plasma core: radial glow + slowly turning noise filaments; brightness follows uLevel (gently). */
const CORE_FRAG = /* glsl */ `
  uniform vec3 uColor; uniform float uTime; uniform float uLevel; varying vec2 vUv;
  ${NOISE_GLSL}
  void main() {
    vec2 p = vUv - 0.5;
    float d = length(p) * 2.0;
    if (d > 1.0) discard;
    float ang = atan(p.y, p.x);
    float n = noise(vec3(p * 5.0, uTime * 0.35));
    float fil = pow(0.5 + 0.5 * sin(ang * 4.0 + uTime * 0.9 + n * 6.0), 3.0);
    float body = smoothstep(1.0, 0.0, d);
    float glow = pow(body, 2.4) * (0.55 + 0.5 * uLevel);
    float ring = smoothstep(0.06, 0.0, abs(d - 0.78)) * 0.35;
    float a = glow + body * (0.18 + 0.25 * uLevel) * fil * n + ring;
    vec3 c = mix(uColor, vec3(1.0), smoothstep(0.55, 1.0, body) * 0.55);
    gl_FragColor = vec4(c * a * (1.0 + 0.6 * uLevel), a);
  }`;

const FLAT_VERT = /* glsl */ `varying vec2 vUv; varying vec3 vPos; void main() { vUv = uv; vPos = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;

/** Dash rings: each quad carries a seed; dashes blink on/off in time slots (rate in Hz) — the "data stream" look. */
const DASH_VERT = /* glsl */ `attribute float aSeed; varying float vSeed; void main() { vSeed = aSeed; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;
const DASH_FRAG = /* glsl */ `
  uniform vec3 uColor; uniform float uTime; uniform float uOpacity; uniform float uRate; uniform float uBase; varying float vSeed;
  float h(float n) { return fract(sin(n) * 43758.5453); }
  void main() {
    float slot = floor(uTime * uRate + vSeed * 9.0);
    float on = step(0.5, h(vSeed * 131.7 + slot * 0.37));
    gl_FragColor = vec4(uColor, uOpacity * mix(uBase, 1.0, on));
  }`;

/** Radar sweep wedge: alpha rises towards the leading edge. */
const SWEEP_FRAG = /* glsl */ `
  uniform vec3 uColor; uniform float uOpacity; uniform float uSpan; varying vec3 vPos;
  void main() {
    float a = atan(vPos.y, vPos.x); if (a < 0.0) a += 6.2831853;
    float t = clamp(a / uSpan, 0.0, 1.0);
    float r = length(vPos.xy);
    gl_FragColor = vec4(uColor, uOpacity * pow(t, 3.0) * smoothstep(0.05, 0.25, r));
  }`;

/** Instanced spectrum bars: brighter towards the tip, with a hot cap. */
const BAR_VERT = /* glsl */ `varying vec2 vUv; void main() { vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * instanceMatrix * vec4(position, 1.0); }`;
const BAR_FRAG = /* glsl */ `
  uniform vec3 uColor; uniform float uOpacity; varying vec2 vUv;
  void main() {
    float a = 0.45 + 0.55 * vUv.y + 1.2 * smoothstep(0.86, 1.0, vUv.y);
    gl_FragColor = vec4(uColor * (1.0 + 0.5 * smoothstep(0.86, 1.0, vUv.y)), uOpacity * a);
  }`;

// ------------------------------------------------------------------------------------------------ constants
const STATE_COLOR: Record<JarvisState, number> = {
  booting: 0x2a86a8,
  idle: 0x34e4f5,
  listening: 0xffb648,
  thinking: 0xc6ecff,
  speaking: 0x34e4f5,
  confirming: 0xffb648,
  error: 0xff5a5a,
};
const N_BARS = 96;
const N_BANDS = 24;
const BAR_R0 = 1.29;
const BAR_MIN = 0.05;
const BAR_MAX = 0.44;
const TAU = Math.PI * 2;
const ADD = { transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide } as const;

type Spin = { obj: THREE.Object3D; speed: number };

function smooth(cur: number, target: number, attack: number, release: number): number {
  return cur + (target - cur) * (target > cur ? attack : release);
}

// ------------------------------------------------------------------------------------------------ geometry helpers
function arcMesh(rIn: number, rOut: number, start: number, len: number, opacity: number, mult = 1): THREE.Mesh<THREE.RingGeometry, THREE.MeshBasicMaterial> {
  const m = new THREE.Mesh(new THREE.RingGeometry(rIn, rOut, Math.max(8, Math.round(len * 40)), 1, start, len), new THREE.MeshBasicMaterial({ ...ADD, opacity }));
  m.userData.mult = mult;
  return m;
}

function lineRing(r: number, opacity: number, segs = 160): THREE.LineLoop {
  const pts: number[] = [];
  for (let i = 0; i < segs; i++) pts.push(Math.cos((i / segs) * TAU) * r, Math.sin((i / segs) * TAU) * r, 0);
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
  return new THREE.LineLoop(g, new THREE.LineBasicMaterial({ transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false }));
}

function tickRing(r0: number, r1: number, n: number, longEvery: number, r1Long: number, opacity: number): THREE.LineSegments {
  const pts: number[] = [];
  for (let i = 0; i < n; i++) {
    const a = (i / n) * TAU;
    const r = i % longEvery === 0 ? r1Long : r1;
    pts.push(Math.cos(a) * r0, Math.sin(a) * r0, 0, Math.cos(a) * r, Math.sin(a) * r, 0);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
  return new THREE.LineSegments(g, new THREE.LineBasicMaterial({ transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false }));
}

/** n dashes between r0..r1, each covering `fill` of its angular pitch; per-dash seed for the flicker shader. */
function dashRing(r0: number, r1: number, n: number, fill: number, opacity: number, rate: number, base: number): THREE.Mesh<THREE.BufferGeometry, THREE.ShaderMaterial> {
  const pos: number[] = [];
  const seed: number[] = [];
  const idx: number[] = [];
  const pitch = TAU / n;
  for (let i = 0; i < n; i++) {
    const a0 = i * pitch;
    const a1 = a0 + pitch * fill;
    const s = Math.random();
    const base4 = i * 4;
    pos.push(Math.cos(a0) * r0, Math.sin(a0) * r0, 0, Math.cos(a1) * r0, Math.sin(a1) * r0, 0, Math.cos(a1) * r1, Math.sin(a1) * r1, 0, Math.cos(a0) * r1, Math.sin(a0) * r1, 0);
    seed.push(s, s, s, s);
    idx.push(base4, base4 + 1, base4 + 2, base4, base4 + 2, base4 + 3);
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("aSeed", new THREE.Float32BufferAttribute(seed, 1));
  g.setIndex(idx);
  const mat = new THREE.ShaderMaterial({
    vertexShader: DASH_VERT,
    fragmentShader: DASH_FRAG,
    uniforms: { uColor: { value: new THREE.Color(1, 1, 1) }, uTime: { value: 0 }, uOpacity: { value: opacity }, uRate: { value: rate }, uBase: { value: base } },
    ...ADD,
  });
  return new THREE.Mesh(g, mat);
}

function dot(r: number, mult: number, opacity = 1): THREE.Mesh<THREE.CircleGeometry, THREE.MeshBasicMaterial> {
  const m = new THREE.Mesh(new THREE.CircleGeometry(r, 20), new THREE.MeshBasicMaterial({ ...ADD, opacity }));
  m.userData.mult = mult;
  return m;
}

function haloTexture(): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const ctx = c.getContext("2d")!;
  const g = ctx.createRadialGradient(128, 128, 0, 128, 128, 128);
  g.addColorStop(0, "rgba(255,255,255,1)");
  g.addColorStop(0.25, "rgba(255,255,255,0.35)");
  g.addColorStop(0.6, "rgba(255,255,255,0.06)");
  g.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);
  return new THREE.CanvasTexture(c);
}

// ------------------------------------------------------------------------------------------------ depth
const FOV = 36;
const FIT = 2.72; // world units from the centre to the canvas edge: outermost arc 2.214 + caps + room for the bloom to fade
const CAM_D = FIT / Math.tan((FOV * Math.PI) / 360); // the camera distance at which FIT fills the canvas
const RAD = Math.PI / 180;

/** How the reactor carries itself in each state, in degrees: `wobble` = how far the whole thing leans (its axis
 *  slowly circles), `ruler` / `brackets` / `thin` = the tilt of the three outer gimbal rings, `rate` = how fast all
 *  the tilt axes precess (rad/s). Calm and almost square-on when it listens, tumbling when it thinks. */
type Pose = { wobble: number; ruler: number; brackets: number; thin: number; rate: number };
const POSE: Record<JarvisState, Pose> = {
  booting: { wobble: 20, ruler: 22, brackets: 48, thin: -60, rate: 1.1 },
  idle: { wobble: 8, ruler: 6, brackets: 13, thin: -18, rate: 0.26 },
  listening: { wobble: 3, ruler: 3, brackets: 5, thin: -8, rate: 0.4 },
  confirming: { wobble: 3, ruler: 3, brackets: 5, thin: -8, rate: 0.4 },
  thinking: { wobble: 12, ruler: 15, brackets: 32, thin: -40, rate: 1.7 },
  speaking: { wobble: 6, ruler: 6, brackets: 12, thin: -16, rate: 0.5 },
  error: { wobble: 18, ruler: 10, brackets: 25, thin: -30, rate: 0 },
};
type GimbalKey = "ruler" | "brackets" | "thin";
type Gimbal = { g: THREE.Group; key: GimbalKey; phase: number; speed: number; tilt: number };
type Satellite = { obj: THREE.Mesh; orbit: THREE.Group; r: number; speed: number; phase: number; incl: number; node: number };

/** The optional effects this scene implements (main.ts passes the user's switches). */
export type SceneFx = { depth: boolean; energy: boolean };

// ------------------------------------------------------------------------------------------------ scene
export class ReactorScene {
  private renderer: THREE.WebGLRenderer;
  private scene = new THREE.Scene();
  private camera: THREE.PerspectiveCamera;
  private composer: EffectComposer;
  private bloom: UnrealBloomPass;
  private clock = new THREE.Clock();
  private fog = new THREE.Fog(0x000000, CAM_D, CAM_D + 100);

  private root = new THREE.Group(); // scaled by the flight zoom
  private rig = new THREE.Group(); // the reactor's orientation in space
  private layers: { g: THREE.Group; z: number }[] = [];
  private gimbals: Gimbal[] = [];
  private spins: Spin[] = [];
  private basics: THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>[] = [];
  private lines: (THREE.LineLoop | THREE.LineSegments)[] = [];
  private dashes: THREE.Mesh<THREE.BufferGeometry, THREE.ShaderMaterial>[] = [];
  private coreMat: THREE.ShaderMaterial;
  private sweepMat: THREE.ShaderMaterial;
  private sweep: THREE.Mesh;
  private halo: THREE.Sprite;
  private brackets = new THREE.Group();
  private bars: THREE.InstancedMesh;
  private barMat: THREE.ShaderMaterial;
  private barLen = new Float32Array(N_BARS).fill(BAR_MIN);
  private barSeed = new Float32Array(N_BARS).map(() => Math.random());
  private satellites: Satellite[] = [];
  private vortex = new Vortex();
  private ripples = new Ripples();
  private coreBolts: Bolts;
  private ringBolts: Bolts;

  private color = new THREE.Color(STATE_COLOR.booting);
  private targetColor = new THREE.Color(STATE_COLOR.booting);
  private state: JarvisState = "booting";
  private speech = 0;
  private speechTarget = 0;
  private mic = 0;
  private micTarget = 0;
  private bandsOut = new Float32Array(N_BANDS);
  private bandsMic = new Float32Array(N_BANDS);
  private lastSpectrum = { out: 0, mic: 0 };
  private visible = true;
  private raf = 0;
  private spin = 0;
  private flash = 0;
  private boost = 0; // mode-switch surge: rings spin up and the bars flare while the reactor is in flight
  private side = 0; // current CSS size of the (square) canvas
  private pinned = false; // in flight: the canvas size is set by beginFlight(), not by the layout
  private zoom = 1; // in flight: the reactor is drawn at this fraction of the canvas
  private alphaPass: ShaderPass;
  /** Called at the start of every drawn frame, before drawing: whatever it changes (the zoom here, the canvas's CSS
   *  position in transitions.ts) is shown by that very frame, so position and size can never be one frame apart. */
  onFrame: ((now: number) => void) | null = null;
  /** Draw every other frame (~30 fps). For the resting, dimmed corner HUD; ignored while a flight is on. */
  lowPower = false;
  private skipped = false;

  // depth: everything below is eased towards its target, so states and switches blend into each other
  private fx: SceneFx = { depth: true, energy: true };
  private depth = 1; // 0 = flat (the effect is off) … 1 = full depth
  private pose: Pose = { ...POSE.booting };
  private precess = 0;
  private lean = new THREE.Vector2(); // radians: a constant tilt towards the middle of the screen (docked modes)
  private ptrTarget = new THREE.Vector2(); // radians: tilt towards the mouse pointer
  private ptr = new THREE.Vector2();
  private bank = new THREE.Vector2(); // radians: tilt into the direction of a mode-switch flight
  private rippleAt = 0;
  private wasLoud = false;

  private mat4 = new THREE.Matrix4();
  private quat = new THREE.Quaternion();
  private quat2 = new THREE.Quaternion();
  private euler = new THREE.Euler();
  private vec = new THREE.Vector3();
  private scl = new THREE.Vector3();
  private axis = new THREE.Vector3();
  private zAxis = new THREE.Vector3(0, 0, 1);
  private size = new THREE.Vector2();

  constructor(private canvas: HTMLCanvasElement) {
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, premultipliedAlpha: false, powerPreference: "high-performance" });
    this.renderer.setClearColor(0x000000, 0);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.75));
    this.camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 50);
    this.camera.position.set(0, 0, CAM_D);
    this.scene.fog = this.fog;
    this.scene.add(this.root);
    this.root.add(this.rig);

    // The layers run from the core, deepest, out and up to the brackets, nearest: you look *into* the reactor.

    // --- halo + core + centre dot
    this.halo = new THREE.Sprite(new THREE.SpriteMaterial({ map: haloTexture(), transparent: true, opacity: 0.14, blending: THREE.AdditiveBlending, depthWrite: false, fog: false }));
    this.halo.scale.setScalar(2.6);
    this.put(this.halo, -0.55);
    this.coreMat = new THREE.ShaderMaterial({ vertexShader: FLAT_VERT, fragmentShader: CORE_FRAG, uniforms: { uColor: { value: new THREE.Color() }, uTime: { value: 0 }, uLevel: { value: 0 } }, ...ADD });
    this.put(new THREE.Mesh(new THREE.PlaneGeometry(0.84, 0.84), this.coreMat), -0.5);
    this.put(this.addBasic(dot(0.05, 2.6)), -0.42);

    // --- inner ring + radar sweep
    this.addLine(lineRing(0.47, 0.7), 0, -0.36);
    this.sweepMat = new THREE.ShaderMaterial({ vertexShader: FLAT_VERT, fragmentShader: SWEEP_FRAG, uniforms: { uColor: { value: new THREE.Color() }, uOpacity: { value: 0.4 }, uSpan: { value: 1.1 } }, ...ADD });
    this.sweep = this.put(new THREE.Mesh(new THREE.RingGeometry(0.06, 0.46, 48, 1, 0, 1.1), this.sweepMat), -0.36);

    // --- block ring, fine ticks, data ring, gap ring, bar track
    this.addDash(dashRing(0.56, 0.7, 36, 0.62, 0.55, 0.7, 0.45), 0.1, -0.26);
    this.addLine(tickRing(0.78, 0.84, 144, 12, 0.89, 0.5), -0.06, -0.14);
    this.addLine(lineRing(0.95, 0.3), 0.03, -0.08);
    this.addDash(dashRing(1.0, 1.08, 160, 0.5, 0.75, 2.5, 0.12), 0.18, 0);
    const gaps = new THREE.Group();
    for (let i = 0; i < 3; i++) gaps.add(this.addBasic(arcMesh(1.16, 1.175, (i / 3) * TAU, TAU / 3 - 0.35, 0.8, 1.1)));
    this.spins.push({ obj: this.put(gaps, 0.1), speed: -0.12 });
    this.addLine(lineRing(BAR_R0 - 0.02, 0.28), 0, 0.18);

    // --- spectrum bars
    const barGeo = new THREE.PlaneGeometry(1, 1);
    barGeo.translate(0, 0.5, 0); // anchor at the inner end so scale.y extends outward
    this.barMat = new THREE.ShaderMaterial({ vertexShader: BAR_VERT, fragmentShader: BAR_FRAG, uniforms: { uColor: { value: new THREE.Color() }, uOpacity: { value: 0.75 } }, ...ADD });
    this.bars = new THREE.InstancedMesh(barGeo, this.barMat, N_BARS);
    this.bars.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    this.put(this.bars, 0.18);

    // --- ruler: the first of three gimbal rings — each tilts about its own slowly turning axis
    const ruler = new THREE.Group();
    for (const l of [lineRing(1.86, 0.45), tickRing(1.86, 1.905, 90, 15, 1.955, 0.6)]) {
      this.lines.push(l);
      ruler.add(l);
    }
    this.spins.push({ obj: ruler, speed: 0.02 });
    this.gimbal(ruler, 0.3, "ruler", 0.4, 0.7);

    // --- brackets (thick arcs with hot caps) and thin counter-rotating arcs
    const strikes: Gap[] = [];
    for (let i = 0; i < 4; i++) {
      const start = (i / 4) * TAU + 0.35;
      const len = 1.0;
      this.brackets.add(this.addBasic(arcMesh(2.05, 2.12, start, len, 0.85, 1.15)));
      for (const a of [start, start + len]) {
        const cap = dot(0.04, 2.2);
        cap.position.set(Math.cos(a) * 2.085, Math.sin(a) * 2.085, 0);
        this.brackets.add(this.addBasic(cap));
      }
      strikes.push({ r0: 2.085, a0: start + len, r1: 2.085, a1: start + TAU / 4 }); // from this bracket's end cap to the next one's
    }
    this.spins.push({ obj: this.brackets, speed: 0.08 });
    this.gimbal(this.brackets, 0.42, "brackets", 2.1, 1);
    const thin = new THREE.Group();
    for (let i = 0; i < 4; i++) thin.add(this.addBasic(arcMesh(2.2, 2.214, (i / 4) * TAU + 1.9, 0.42, 0.6)));
    this.spins.push({ obj: thin, speed: -0.2 });
    this.gimbal(thin, 0.5, "thin", 4.4, -1.3);

    // --- satellites: three dots on inclined orbits that pass in front of and behind the rings
    for (const [speed, phase, incl, node] of [[0.5, 0, 34, 0.6], [-0.33, 2.1, -26, 2.5], [0.21, 4.0, 42, 4.3]] as const) {
      const d = this.addBasic(dot(0.028, 2.0));
      const orbit = new THREE.Group();
      orbit.add(d);
      this.put(orbit, 0.3);
      this.satellites.push({ obj: d, orbit, r: 1.955, speed, phase, incl: incl * RAD, node });
    }

    // --- energy (energy.ts): particles while thinking, arcs and ripples while speaking
    this.rig.add(this.vortex.group);
    this.put(this.ripples.group, 0.22);
    this.coreBolts = new Bolts(
      () => {
        const a = Math.random() * TAU;
        return { r0: 0.14, a0: a, r1: Math.random() < 0.4 ? 0.8 : 0.5, a1: a + (Math.random() - 0.5) * 0.5 };
      },
      3, 16, 0.07, 0.022,
    );
    this.put(this.coreBolts.mesh, -0.3);
    this.ringBolts = new Bolts(() => strikes[Math.floor(Math.random() * strikes.length)], 4, 13, 0.1, 0.03);
    this.brackets.add(this.ringBolts.mesh);

    // --- post
    this.composer = new EffectComposer(this.renderer);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.bloom = new UnrealBloomPass(new THREE.Vector2(512, 512), 0.35, 0.5, 0.28);
    this.composer.addPass(this.bloom);
    this.composer.addPass(new OutputPass());
    this.alphaPass = new ShaderPass(ALPHA_FROM_LUMA);
    this.composer.addPass(this.alphaPass);

    new ResizeObserver(() => this.resize()).observe(canvas.parentElement ?? document.body);
    this.resize(true);
    document.addEventListener("visibilitychange", () => this.setVisible(!document.hidden));
    this.loop();
  }

  /** Add `obj` to the reactor `z` world units in front of (+) or behind (−) its middle plane. frame() shrinks or grows
   *  each layer so that, seen square-on, it is exactly as big as if it lay in the plane: flat, the picture is the
   *  classic reactor — and any tilt shows the depth. */
  private put<T extends THREE.Object3D>(obj: T, z: number): T {
    const g = new THREE.Group();
    g.add(obj);
    this.rig.add(g);
    this.layers.push({ g, z });
    return obj;
  }
  /** A layer that also tilts: about an axis in its plane at angle `phase`, which precesses at `speed` × the pose's rate. */
  private gimbal(obj: THREE.Object3D, z: number, key: GimbalKey, phase: number, speed: number): void {
    const g = new THREE.Group();
    g.add(obj);
    this.put(g, z);
    this.gimbals.push({ g, key, phase, speed, tilt: POSE.booting[key] });
  }
  private addBasic<T extends THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>>(m: T): T {
    this.basics.push(m);
    return m;
  }
  private addLine(l: THREE.LineLoop | THREE.LineSegments, speed: number, z: number): void {
    this.lines.push(l);
    this.put(l, z);
    if (speed) this.spins.push({ obj: l, speed });
  }
  private addDash(d: THREE.Mesh<THREE.BufferGeometry, THREE.ShaderMaterial>, speed: number, z: number): void {
    this.dashes.push(d);
    this.put(d, z);
    this.spins.push({ obj: d, speed });
  }

  // ---- public API --------------------------------------------------------------------------
  setState(s: JarvisState): void {
    this.state = s;
    this.targetColor.setHex(STATE_COLOR[s] ?? STATE_COLOR.idle);
  }
  /** RMS of Jarvis' voice 0..1 (~40 Hz). Drives the *mild* light pulse; the bars use the spectrum. */
  setSpeechLevel(v: number): void {
    this.speechTarget = Math.min(1, Math.max(0, v) * 1.1);
  }
  /** Mic RMS 0..1 while listening (~12 Hz). */
  setMicLevel(v: number): void {
    this.micTarget = Math.min(1, Math.max(0, v) * 2.2);
  }
  /** 24 bands 0..1 from the backend (out: 25 Hz, mic: ~12 Hz). */
  setSpectrum(source: "out" | "mic", bands: number[]): void {
    const dst = source === "out" ? this.bandsOut : this.bandsMic;
    for (let i = 0; i < N_BANDS; i++) dst[i] = bands[i] ?? 0;
    this.lastSpectrum[source] = performance.now();
  }
  setVisible(v: boolean): void {
    if (v === this.visible) return;
    this.visible = v;
    if (v) {
      this.clock.getDelta();
      this.loop();
    } else cancelAnimationFrame(this.raf);
  }
  /** Wake flash: brackets kick outwards, the core blinks once and a ring runs out from it. */
  pulse(): void {
    this.flash = 1;
    if (this.fx.energy) this.ripples.spawn(0.4, 2.45, 0.6, 0.9);
  }
  /** The reactor has just landed in a new layout: a softer kick and one ring. */
  land(): void {
    this.flash = Math.max(this.flash, 0.6);
    if (this.fx.energy) this.ripples.spawn(1.0, 2.5, 0.55, 0.8);
  }
  /** Mode switch: the rings spin up and the bars flare for about a second (no brightness flash). */
  surge(): void {
    this.boost = 1;
  }
  /** Which optional effects are on. Depth blends in and out over a moment; the energy effects simply stop. */
  setFx(fx: SceneFx): void {
    this.fx = { ...fx };
  }
  /** A constant lean (−1..1 each way; x right, y up) — the docked reactor turns a little towards the middle of the screen. */
  setLean(x: number, y: number): void {
    this.lean.set(x * 7 * RAD, y * 7 * RAD);
  }
  /** Where the mouse is relative to the reactor (−1..1; x right, y up): it turns a little towards it. */
  setPointer(x: number, y: number): void {
    this.ptrTarget.set(Math.max(-1, Math.min(1, x)) * 9 * RAD, Math.max(-1, Math.min(1, y)) * 9 * RAD);
  }
  /** In flight: bank into the direction of travel (screen direction dx, dy; `amount` 0..1). Takes effect with the next frame. */
  setBank(dx: number, dy: number, amount: number): void {
    const l = Math.hypot(dx, dy) || 1;
    this.bank.set((dx / l) * amount * 30 * RAD, (-dy / l) * amount * 30 * RAD);
  }
  /** Start a mode-switch flight: pin the canvas to `side` CSS px (the larger of the reactor's old and new sizes; it
   *  stays centred on its grid cell) and draw the reactor at `zoom` × that size — redrawn before this returns, so the
   *  frame that shows the new layout already shows the reactor exactly as big as it was in the old one. */
  beginFlight(side: number, zoom: number): void {
    this.pinned = true;
    this.zoom = zoom;
    this.canvas.style.width = this.canvas.style.height = `${side}px`;
    this.setSide(Math.max(1, Math.round(side)));
  }
  /** In flight: the reactor's size as a fraction of the pinned canvas. Takes effect with the next drawn frame. */
  setZoom(zoom: number): void {
    this.zoom = zoom;
  }
  /** The flight is over: the layout sizes the canvas again and the reactor fills it (redrawn before this returns). */
  endFlight(): void {
    if (!this.pinned) return;
    this.pinned = false;
    this.zoom = 1;
    this.bank.set(0, 0);
    this.onFrame = null;
    this.canvas.style.width = this.canvas.style.height = "";
    this.resize(true);
  }

  // ---- internals ---------------------------------------------------------------------------
  private resize(redraw = false): void {
    if (this.pinned) return; // in flight the size is ours, not the layout's
    const el = this.canvas.parentElement ?? document.body;
    this.setSide(Math.max(1, Math.min(el.clientWidth, el.clientHeight)), redraw); // the canvas is the largest centred square
  }

  /** Size the drawing buffer for a canvas of `side` CSS px and draw at once (or just draw, if only the zoom changed). */
  private setSide(side: number, redraw = true): void {
    if (side !== this.side) {
      this.side = side;
      this.renderer.setSize(side, side, false);
      this.composer.setSize(side, side);
      this.camera.aspect = 1;
      this.camera.updateProjectionMatrix();
      redraw = true; // setSize() cleared the buffer: draw now, not at the next rAF (see the header comment)
    }
    if (redraw) this.draw();
  }

  /** Band value at position s∈[0,1] along one mirrored half (0 = bottom/low, 1 = top/high), linear interpolation. */
  private bandAt(src: Float32Array, s: number): number {
    const x = s * (N_BANDS - 1);
    const i = Math.min(N_BANDS - 2, Math.floor(x));
    const f = x - i;
    return src[i] * (1 - f) + src[i + 1] * f;
  }

  private loop = (): void => {
    if (!this.visible) return;
    this.raf = requestAnimationFrame(this.loop);
    if (this.lowPower && !this.pinned && (this.skipped = !this.skipped)) return;
    this.onFrame?.(performance.now());
    this.frame(Math.min(this.clock.getDelta(), 0.05));
  };

  /** Redraw the current instant (after a resize or a zoom change) without advancing anything. */
  private draw(): void {
    this.frame(0);
  }

  /** Where everything stands in space for this frame: the layers' depths, the gimbals' tilts, the whole rig's lean. */
  private orient(dt: number, st: JarvisState): void {
    const ease = 1 - Math.exp(-dt * 2.4);
    this.depth += ((this.fx.depth ? 1 : 0) - this.depth) * (1 - Math.exp(-dt * 3.5));
    const d = this.depth < 0.002 ? 0 : this.depth;
    const target = POSE[st];
    const pose = this.pose;
    pose.wobble += (target.wobble - pose.wobble) * ease;
    pose.rate += (target.rate - pose.rate) * ease;
    this.precess += dt * pose.rate;
    this.ptr.lerp(this.ptrTarget, 1 - Math.exp(-dt * 5));

    for (const l of this.layers) {
      l.g.position.z = l.z * d;
      l.g.scale.setScalar((CAM_D - l.z * d) / CAM_D);
    }
    for (const gm of this.gimbals) {
      gm.tilt += (target[gm.key] - gm.tilt) * ease;
      const extra = gm.key === "brackets" ? this.speech * 9 : 0; // the brackets rock with his voice
      const a = gm.phase + this.precess * gm.speed;
      gm.g.quaternion.setFromAxisAngle(this.axis.set(Math.cos(a), Math.sin(a), 0), (gm.tilt + extra) * RAD * d);
    }
    for (const s of this.satellites) s.orbit.quaternion.setFromAxisAngle(this.axis.set(Math.cos(s.node), Math.sin(s.node), 0), s.incl * d);

    // the rig: wobble about a slowly circling axis, then the lean / pointer / flight bank (all small angles)
    const w = this.precess * 0.6;
    this.quat.setFromAxisAngle(this.axis.set(Math.cos(w), Math.sin(w), 0), pose.wobble * RAD * d);
    this.euler.set(-(this.lean.y + this.ptr.y + this.bank.y) * d, (this.lean.x + this.ptr.x + this.bank.x) * d, 0);
    this.rig.quaternion.setFromEuler(this.euler).multiply(this.quat);

    // depth cue: what tilts away from the viewer dims a little (basic and line materials only; additive on black)
    this.fog.near = CAM_D - 0.2;
    this.fog.far = CAM_D + 0.2 + 3.8 / Math.max(d, 0.01);
  }

  /** Advance the animation by `dt` seconds and draw. */
  private frame(dt: number): void {
    const t = this.clock.elapsedTime;
    const st = this.state;
    const listening = st === "listening" || st === "confirming";
    const thinking = st === "thinking";
    const speaking = st === "speaking";
    const now = performance.now();

    // smoothing: fast attack, slow release
    this.speech = smooth(this.speech, speaking ? this.speechTarget : 0, 0.5, 0.1);
    this.mic = smooth(this.mic, listening ? this.micTarget : 0, 0.5, 0.12);
    this.flash = Math.max(0, this.flash - dt * 1.6);
    this.boost = Math.max(0, this.boost - dt * 1.1);
    if (dt > 0) this.color.lerp(this.targetColor, 0.07);
    const surge = this.boost * this.boost * (3 - 2 * this.boost); // eased 1 → 0

    // one scalar "energy" for the gentle light pulse
    const energy = Math.min(1, Math.max(this.speech, this.mic * 0.6, thinking ? 0.2 + 0.1 * Math.sin(t * 6) : 0) + this.flash * 0.8 + surge * 0.25);
    const speedMul = (st === "error" ? 0.15 : st === "booting" ? 0.5 : listening ? 1.7 : thinking ? 3.4 : speaking ? 1.25 : 1) * (1 + this.flash * 2 + surge * 3.5);

    // in flight the reactor is drawn smaller than its (pinned) canvas — see beginFlight()
    this.root.scale.setScalar(this.zoom);
    this.alphaPass.uniforms.uZoom.value = this.zoom;
    this.orient(dt, st);

    // rotations
    this.spin += dt * speedMul;
    for (const s of this.spins) s.obj.rotation.z += dt * s.speed * speedMul;
    this.sweep.rotation.z -= dt * (st === "error" ? 0 : listening ? 3.2 : thinking ? 6 : speaking ? 1.6 : 0.9);
    for (const s of this.satellites) {
      const a = s.phase + t * s.speed * (thinking ? 2.5 : 1);
      s.obj.position.set(Math.cos(a) * s.r, Math.sin(a) * s.r, 0);
    }

    // colours
    const c = this.color;
    for (const m of this.basics) m.material.color.copy(c).multiplyScalar((m.userData.mult as number) ?? 1);
    for (const l of this.lines) (l.material as THREE.LineBasicMaterial).color.copy(c);
    for (const d of this.dashes) {
      d.material.uniforms.uColor.value.copy(c);
      d.material.uniforms.uTime.value = t;
    }
    this.dashes[1].material.uniforms.uRate.value = thinking ? 9 : speaking ? 4 : 2.5;
    this.coreMat.uniforms.uColor.value.copy(c);
    this.coreMat.uniforms.uTime.value = t;
    this.coreMat.uniforms.uLevel.value = energy;
    this.sweepMat.uniforms.uColor.value.copy(c);
    this.sweepMat.uniforms.uOpacity.value = listening ? 0.6 : thinking ? 0.5 : 0.32;
    (this.halo.material as THREE.SpriteMaterial).color.copy(c);
    (this.halo.material as THREE.SpriteMaterial).opacity = 0.1 + 0.22 * energy;
    this.halo.scale.setScalar(2.6 + 0.5 * energy);
    this.barMat.uniforms.uColor.value.copy(c);
    this.barMat.uniforms.uOpacity.value = 0.6 + 0.3 * Math.max(this.speech, this.mic);

    // brackets breathe (not flash) with the voice
    this.brackets.scale.setScalar(1 + 0.05 * energy + (listening ? 0.04 : 0) + this.flash * 0.08);

    // --- energy: particles into the core while he thinks; arcs and outgoing ripples with his voice, incoming with yours
    const on = this.fx.energy;
    this.renderer.getDrawingBufferSize(this.size);
    const px = this.size.y * this.zoom; // how many pixels tall the reactor is drawn
    this.vortex.update(dt, t, on && thinking ? 1 : on && st === "booting" ? 0.3 : 0, c, px / (2 * Math.tan(FOV * RAD * 0.5)), Math.min(1, Math.max(0.28, px / 1050)));
    this.coreBolts.update(dt, on && speaking ? this.speech : 0, c);
    this.ringBolts.update(dt, on && speaking ? this.speech : 0, c);
    const loud = speaking ? this.speech > 0.3 : listening && this.mic > 0.34;
    if (on && loud && !this.wasLoud && now - this.rippleAt > 230) {
      this.rippleAt = now;
      if (speaking) this.ripples.spawn(0.5, 2.4, 0.9, 0.5 + 0.4 * this.speech);
      else this.ripples.spawn(2.3, 0.55, 0.7, 0.55);
    }
    this.wasLoud = loud;
    this.ripples.update(dt, c);

    // --- bars: length per bar from the spectrum (speaking / listening) or a state animation
    const outFresh = now - this.lastSpectrum.out < 400;
    const micFresh = now - this.lastSpectrum.mic < 600;
    for (let i = 0; i < N_BARS; i++) {
      const u = i / N_BARS;
      const ang = -Math.PI / 2 + u * TAU;
      const s = u < 0.5 ? u * 2 : (1 - u) * 2; // mirrored halves, low at the bottom
      const seed = this.barSeed[i];
      let target: number;
      if (speaking && outFresh) {
        const b = this.bandAt(this.bandsOut, s);
        target = BAR_MIN + BAR_MAX * b * (0.9 + 0.1 * Math.sin(t * 9 + seed * TAU));
      } else if (listening && micFresh) {
        const b = Math.max(0, this.bandAt(this.bandsMic, s) - 0.1) * 1.25;
        target = BAR_MIN + BAR_MAX * 0.8 * b + 0.015 * Math.sin(t * 5 + i * 0.4);
      } else if (listening) {
        target = BAR_MIN + 0.3 * this.mic * (0.5 + 0.5 * Math.sin(t * 7 + seed * TAU)) + 0.012 * Math.sin(t * 5 + i * 0.4);
      } else if (thinking) {
        const p1 = Math.pow(Math.max(0, Math.sin(ang * 2 + t * 5.5)), 6);
        const p2 = Math.pow(Math.max(0, Math.sin(-ang * 3 + t * 7.3)), 10);
        target = 0.06 + 0.3 * p1 + 0.14 * p2 + 0.02 * seed;
      } else if (st === "error") {
        target = 0.03;
      } else if (st === "booting") {
        target = BAR_MIN + 0.12 * Math.pow(Math.max(0, Math.sin(ang - t * 2.5)), 4);
      } else {
        // idle: a slow wave travels around the ring so it reads as alive without flashing
        target = BAR_MIN + 0.05 * (0.5 + 0.5 * Math.sin(t * 1.4 - ang * 3)) + this.flash * 0.25 * seed;
      }
      // mode switch: one bright lobe sweeps round the ring while the reactor flies
      if (surge > 0) target += surge * 0.3 * Math.pow(Math.max(0, Math.sin(ang - t * 9)), 4);
      this.barLen[i] = smooth(this.barLen[i], target, 0.55, 0.11);
      this.quat2.setFromAxisAngle(this.zAxis, ang - Math.PI / 2);
      this.vec.set(Math.cos(ang) * BAR_R0, Math.sin(ang) * BAR_R0, 0);
      this.scl.set(0.02, this.barLen[i], 1);
      this.mat4.compose(this.vec, this.quat2, this.scl);
      this.bars.setMatrixAt(i, this.mat4);
    }
    this.bars.instanceMatrix.needsUpdate = true;

    // light level: mild
    this.bloom.strength = 0.33 + 0.22 * energy;
    this.composer.render();
  }
}
