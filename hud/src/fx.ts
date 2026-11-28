/** Screen-side visual effects. Everything here is optional and sits behind its own switch (ws.ts FX → body classes
 *  `fx-frame`, `fx-landing`, `fx-details`; the reactor's own two, depth and energy, live in scene.ts / energy.ts):
 *
 *   frame    full interface only — a bezel of corner brackets and rulers round the screen with markers that follow
 *            the mouse, a faint hex grid behind the reactor with cells that light up, two instrument arcs flanking
 *            the reactor, a slow scan band, and wiring from the reactor to every instrument with pulses running along it
 *   landing  mode switch — when the reactor lands, a shockwave runs out from it; in its wake the wiring is traced
 *            from the reactor, each instrument's outline is drawn from the point its wire reaches, and its contents
 *            flicker on (transitions.ts calls shockwave() and trace())
 *   details  decode(): text that resolves out of scrambled glyphs; the rest of this switch is plain CSS (fx.css)
 *
 *  Cost: the frame is static vector art rasterised once; what moves is either composited (transforms, opacity) or a
 *  few thin SVG strokes for well under a second. Nothing here runs in the compact corner mode except the shockwave. */

import "./fx.css";

const SVG = "http://www.w3.org/2000/svg";
const HEX_R = 26; // hex cell radius, px (flat-top)
const HEX_H = Math.sqrt(3) * HEX_R;
const WIRE_SPEED = 2100; // px/s: how fast a trace runs along the wiring
const OUTLINE_MS = 210;
const SHOW_MS = 200;

type Disc = { cx: number; cy: number; r: number };
type Seg = { el: SVGPathElement; len: number; at: number }; // `at` = distance from the reactor at which this segment starts
type Tap = { tile: HTMLElement; x: number; y: number; at: number };

const svg = <K extends keyof SVGElementTagNameMap>(tag: K, attrs: Record<string, string | number> = {}, parent?: Element): SVGElementTagNameMap[K] => {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  parent?.appendChild(e);
  return e;
};
const div = (id: string, parent: Element, cls = ""): HTMLDivElement => {
  const e = document.createElement("div");
  e.id = id;
  if (cls) e.className = cls;
  parent.appendChild(e);
  return e;
};
const on = (k: "frame" | "landing" | "details"): boolean => document.body.classList.contains(`fx-${k}`);
const cinematic = (): boolean => document.body.classList.contains("cinematic");

let hud: HTMLElement;
let frame: HTMLDivElement;
let bezel: SVGSVGElement;
let arcs: HTMLDivElement;
let hexLit: HTMLDivElement;
let marks: HTMLElement[] = [];
let wires: SVGSVGElement;
let shock: HTMLDivElement;
let segs: Seg[] = [];
let taps: Tap[] = [];
let pulseTimer: number | undefined;

/** The reactor as the eye sees it: centre and the radius of its outermost ring, relative to `ref`'s box. */
function reactorDisc(ref: Element): Disc {
  const c = document.getElementById("scene")!.getBoundingClientRect();
  const o = ref.getBoundingClientRect();
  return { cx: c.left + c.width / 2 - o.left, cy: c.top + c.height / 2 - o.top, r: (c.width / 2) * 0.815 };
}

// ------------------------------------------------------------------------------------------------ frame
/** Honeycomb as a tiling background: one hexagon plus the edge that links it to the next column. */
function hexTile(): string {
  const r = HEX_R;
  const h = HEX_H;
  const d = `M0,${h / 2} L${r / 2},0 L${1.5 * r},0 L${2 * r},${h / 2} L${1.5 * r},${h} L${r / 2},${h} Z M${2 * r},${h / 2} L${3 * r},${h / 2}`;
  const s = `<svg xmlns='${SVG}' width='${3 * r}' height='${h}'><path d='${d}' fill='none' stroke='rgb(150,225,255)' stroke-width='1'/></svg>`;
  return `url("data:image/svg+xml,${encodeURIComponent(s)}")`;
}

function buildFrame(): void {
  frame = div("frame", document.body);
  document.body.insertBefore(frame, hud); // behind the HUD's own content
  const hex = div("frame-hex", frame);
  hex.style.backgroundImage = hexTile();
  hexLit = div("frame-hexlit", frame);
  div("frame-sweep", frame);
  arcs = div("frame-arcs", frame);
  bezel = svg("svg", { id: "frame-bezel" }, frame);
  for (const side of ["l", "r", "t", "b"]) marks.push(div(`frame-mark-${side}`, frame, "frame-mark"));
}

/** Where the reactor sits in the full interface — measured, if another mode is showing, by applying that layout for
 *  the length of this call (nothing is painted in between). It lets the frame be laid out, and rasterised, at start-up
 *  instead of in the middle of the first switch. */
let measured: { key: string; disc: Disc } | null = null; // the answer only depends on the viewport's size
function cinematicDisc(): Disc {
  const b = document.body;
  const key = `${document.documentElement.clientWidth}x${document.documentElement.clientHeight}`;
  if (measured?.key === key) return measured.disc;
  let disc: Disc;
  if (cinematic()) disc = reactorDisc(document.documentElement);
  else {
    const was = ["compact", "panel"].filter((m) => b.classList.contains(m));
    b.classList.remove(...was);
    b.classList.add("cinematic");
    disc = reactorDisc(document.documentElement);
    b.classList.remove("cinematic");
    b.classList.add(...was);
  }
  measured = { key, disc };
  return disc;
}

/** Corner brackets, rulers along all four edges, the flanking arcs and the lit hex cells — sized to the viewport. */
function layoutFrame(): void {
  const W = document.documentElement.clientWidth;
  const H = document.documentElement.clientHeight;
  const d = cinematicDisc();
  const key = `${W}x${H}:${d.cx.toFixed(1)},${d.cy.toFixed(1)},${d.r.toFixed(1)}`;
  if (frame.dataset.key === key) return; // nothing moved: keep what is already drawn (and rasterised)
  frame.dataset.key = key;
  frame.style.setProperty("--rx", `${d.cx}px`);
  frame.style.setProperty("--ry", `${d.cy}px`);
  frame.style.setProperty("--rr", `${d.r}px`);

  // --- bezel
  bezel.setAttribute("viewBox", `0 0 ${W} ${H}`);
  bezel.replaceChildren();
  const m = 12; // inset from the screen edge
  const arm = 78; // length of a corner bracket's arms
  for (const [sx, sy] of [[1, 1], [-1, 1], [1, -1], [-1, -1]] as const) {
    const x = sx > 0 ? m : W - m;
    const y = sy > 0 ? m : H - m;
    svg("path", { class: "bracket", d: `M${x},${y + sy * arm} V${y} H${x + sx * arm}`, pathLength: 1 }, bezel);
    svg("path", { class: "notch", d: `M${x},${y} l${sx * 9},0 l${-sx * 9},${sy * 9} Z` }, bezel);
    svg("path", { class: "bracket thin", d: `M${x + sx * 5},${y + sy * (arm + 10)} v${sy * 26} M${x + sx * (arm + 10)},${y + sy * 5} h${sx * 26}`, pathLength: 1 }, bezel);
  }
  const ticks = (from: number, to: number, at: (p: number, len: number) => string): string => {
    let out = "";
    for (let p = from, i = 0; p <= to; p += 12, i++) out += at(p, i % 10 === 0 ? 11 : i % 5 === 0 ? 7 : 4);
    return out;
  };
  const gap = m + arm + 44; // rulers stop short of the corner brackets
  svg("path", { class: "ruler", d: ticks(gap, H - gap, (p, l) => `M${m},${p} h${l}`) + ticks(gap, H - gap, (p, l) => `M${W - m},${p} h${-l}`) }, bezel);
  svg("path", { class: "ruler", d: ticks(gap, W - gap, (p, l) => `M${p},${m} v${l * 0.7}`) + ticks(gap, W - gap, (p, l) => `M${p},${H - m} v${-l * 0.7}`) }, bezel);

  // --- arcs flanking the reactor: a ticked outer arc and two heavier dashes each side, with a marker on the axis
  const r1 = d.r * 1.16;
  const r2 = d.r * 1.25;
  const size = Math.ceil(r2 * 2 + 40);
  const c = size / 2;
  const pt = (r: number, deg: number): string => `${(c + r * Math.cos((deg * Math.PI) / 180)).toFixed(1)},${(c + r * Math.sin((deg * Math.PI) / 180)).toFixed(1)}`;
  const arc = (r: number, a0: number, a1: number): string => `M${pt(r, a0)} A${r},${r} 0 0 1 ${pt(r, a1)}`;
  let fine = "";
  let heavy = "";
  let tick = "";
  let tri = "";
  for (const mid of [0, 180]) {
    fine += arc(r2, mid - 46, mid + 46);
    heavy += arc(r1, mid - 30, mid - 8) + arc(r1, mid + 8, mid + 30);
    for (let a = -46; a <= 46; a += 2) tick += `M${pt(r2, mid + a)} L${pt(r2 + (a % 10 === 0 ? 9 : 4), mid + a)}`;
    tri += `M${pt(r1 - 7, mid)} L${pt(r1 + 3, mid - 1.6)} L${pt(r1 + 3, mid + 1.6)} Z`;
  }
  arcs.style.width = arcs.style.height = `${size}px`;
  arcs.innerHTML = `<svg xmlns="${SVG}" viewBox="0 0 ${size} ${size}"><path class="fine" d="${fine}"/><path class="fine" d="${tick}"/><path class="heavy" d="${heavy}"/><path class="tri" d="${tri}"/></svg>`;

  // --- a dozen hex cells that glow now and then, on the same lattice as the background, in a ring round the reactor
  hexLit.replaceChildren();
  const cells: [number, number][] = [];
  for (let i = -1; i * 3 * HEX_R < W + 3 * HEX_R; i++) {
    for (let j = -1; j * HEX_H < H + HEX_H; j++) {
      cells.push([HEX_R + 3 * HEX_R * i, HEX_H / 2 + HEX_H * j], [2.5 * HEX_R + 3 * HEX_R * i, HEX_H * j]);
    }
  }
  const ring = cells.filter(([x, y]) => {
    const q = Math.hypot(x - d.cx, y - d.cy) / d.r;
    return q > 1.32 && q < 2.05;
  });
  let seed = 11;
  const rnd = (): number => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  for (let k = 0; k < 14 && ring.length; k++) {
    const [x, y] = ring.splice(Math.floor(rnd() * ring.length), 1)[0];
    const cell = document.createElement("i");
    cell.style.left = `${x - HEX_R}px`;
    cell.style.top = `${y - HEX_H / 2}px`;
    cell.style.width = `${2 * HEX_R}px`;
    cell.style.height = `${HEX_H}px`;
    cell.style.animationDuration = `${5 + rnd() * 7}s`;
    cell.style.animationDelay = `${-rnd() * 12}s`;
    hexLit.appendChild(cell);
  }
}

/** The four little markers on the rulers follow the mouse (full interface only). */
function trackPointer(e: PointerEvent): void {
  if (!cinematic() || !on("frame")) return;
  const W = document.documentElement.clientWidth;
  const H = document.documentElement.clientHeight;
  const y = Math.min(H - 60, Math.max(60, e.clientY));
  const x = Math.min(W - 60, Math.max(60, e.clientX));
  marks[0].style.transform = `translate(13px, ${y}px)`;
  marks[1].style.transform = `translate(${W - 13}px, ${y}px) rotate(180deg)`;
  marks[2].style.transform = `translate(${x}px, 13px) rotate(90deg)`;
  marks[3].style.transform = `translate(${x}px, ${H - 13}px) rotate(-90deg)`;
  frame.classList.add("tracking");
}

/** The frame draws itself: brackets from the corners, the arcs swinging in (called when the full interface lands). */
function frameIn(): void {
  if (!on("frame")) return;
  frame.classList.add("live");
  bezel.querySelectorAll<SVGPathElement>(".bracket").forEach((p, i) =>
    p.animate([{ strokeDasharray: "1 1", strokeDashoffset: 1 }, { strokeDasharray: "1 1", strokeDashoffset: 0 }], { duration: 520, delay: 60 + (i % 2) * 90, easing: "cubic-bezier(.3,.7,.2,1)", fill: "backwards" }),
  );
  arcs.animate(
    [
      { opacity: 0, transform: "translate(-50%, -50%) rotate(-38deg) scale(0.9)" },
      { opacity: 1, transform: "translate(-50%, -50%) rotate(0deg) scale(1)" },
    ],
    { duration: 720, easing: "cubic-bezier(.2,.8,.2,1)", composite: "replace" },
  );
}

// ------------------------------------------------------------------------------------------------ wiring
/** Lay the wiring out for the current layout: from the reactor a trunk to a bus beside (or above) each group of
 *  instruments, and a short tap from the bus into every instrument. Returns nothing; trace() animates what it built. */
function buildWires(): void {
  wires.replaceChildren();
  segs = [];
  taps = [];
  const body = document.body;
  if (body.classList.contains("compact")) return;
  const o = hud.getBoundingClientRect();
  const d = reactorDisc(hud);
  const tiles = Array.from(hud.querySelectorAll<HTMLElement>(".tile")).filter((t) => t.getClientRects().length > 0);
  const boxes = tiles.map((t) => {
    const r = t.getBoundingClientRect();
    return { tile: t, l: r.left - o.left, t: r.top - o.top, r: r.right - o.left, b: r.bottom - o.top, bare: t.classList.contains("bare") };
  });
  const seg = (dd: string, len: number, at: number, cls = "wire"): void => {
    segs.push({ el: svg("path", { class: cls, d: dd, pathLength: 1 }, wires), len, at });
  };
  const node = (x: number, y: number): void => void svg("circle", { class: "node", cx: x, cy: y, r: 2.2 }, wires);

  const left = boxes.filter((b) => b.r < d.cx - d.r);
  const right = boxes.filter((b) => b.l > d.cx + d.r);
  const below = boxes.filter((b) => !left.includes(b) && !right.includes(b) && b.t > d.cy);
  for (const [group, dir] of [[left, -1], [right, 1]] as const) {
    if (!group.length) continue;
    const edge = dir < 0 ? Math.max(...group.map((b) => b.r)) : Math.min(...group.map((b) => b.l));
    const x0 = d.cx + dir * d.r * 1.03; // on the reactor's rim
    const bus = edge - dir * Math.min(11, Math.abs(x0 - edge) / 2);
    const trunk = Math.abs(bus - x0);
    seg(`M${x0},${d.cy} H${bus}`, trunk, 0);
    node(x0, d.cy);
    const ys = group.map((b) => (b.t + b.b) / 2);
    for (const end of [Math.min(d.cy, ...ys), Math.max(d.cy, ...ys)]) if (Math.abs(end - d.cy) > 1) seg(`M${bus},${d.cy} V${end}`, Math.abs(end - d.cy), trunk);
    group.forEach((b, i) => {
      const at = trunk + Math.abs(ys[i] - d.cy);
      const x = dir < 0 ? b.r : b.l;
      seg(`M${bus},${ys[i]} H${x}`, Math.abs(x - bus), at);
      node(x, ys[i]);
      taps.push({ tile: b.tile, x, y: ys[i], at: at + Math.abs(x - bus) });
    });
  }
  if (below.length) {
    const y0 = d.cy + d.r * 1.03;
    const top = Math.min(...below.map((b) => b.t));
    const single = below.length === 1;
    const bus = single ? top : top - Math.min(6, (top - y0) / 2);
    const trunk = Math.max(0, bus - y0);
    if (trunk > 2) {
      seg(`M${d.cx},${y0} V${bus}`, trunk, 0);
      node(d.cx, y0);
    }
    const xs = below.map((b) => (single ? d.cx : (b.l + b.r) / 2));
    if (!single) for (const end of [Math.min(d.cx, ...xs), Math.max(d.cx, ...xs)]) if (Math.abs(end - d.cx) > 1) seg(`M${d.cx},${bus} H${end}`, Math.abs(end - d.cx), trunk);
    below.forEach((b, i) => {
      const at = trunk + Math.abs(xs[i] - d.cx);
      if (!single) {
        seg(`M${xs[i]},${bus} V${b.t}`, Math.abs(b.t - bus), at);
        node(xs[i], b.t);
      }
      taps.push({ tile: b.tile, x: xs[i], y: b.t, at: at + Math.abs(b.t - bus) });
    });
  }
}

/** Two polylines that start at (x, y) on the tile's border and run round it in opposite directions to meet opposite. */
function outline(tile: HTMLElement, x: number, y: number): [string, string] {
  const o = hud.getBoundingClientRect();
  const r = tile.getBoundingClientRect();
  const l = r.left - o.left;
  const t = r.top - o.top;
  const w = r.width;
  const h = r.height;
  const P = 2 * (w + h);
  // perimeter position, clockwise from the top-left corner
  const at = (s: number): [number, number] => {
    s = ((s % P) + P) % P;
    if (s <= w) return [l + s, t];
    if (s <= w + h) return [l + w, t + s - w];
    if (s <= 2 * w + h) return [l + w - (s - w - h), t + h];
    return [l, t + h - (s - 2 * w - h)];
  };
  const corners = [0, w, w + h, 2 * w + h];
  const s0 = Math.abs(y - t) < 1 ? x - l : Math.abs(x - (l + w)) < 1 ? w + (y - t) : Math.abs(y - (t + h)) < 1 ? w + h + (l + w - x) : 2 * w + h + (t + h - y);
  const walk = (dir: 1 | -1): string => {
    // the corners met on the way, by distance, then the point half-way round
    const turns = corners.map((c) => (((dir * (c - s0)) % P) + P) % P).filter((q) => q > 0.5 && q < P / 2 - 0.5).sort((a, b) => a - b);
    return "M" + [0, ...turns, P / 2].map((q) => at(s0 + dir * q).map((v) => v.toFixed(1)).join(",")).join(" L");
  };
  return [walk(1), walk(-1)];
}

/** Trace the wiring out from the reactor and bring the instruments in, each when its wire arrives.
 *  `tiles` are the instruments to reveal (they must be invisible when this is called — transitions.ts sees to that). */
export function trace(tiles: HTMLElement[]): Promise<void> {
  buildWires();
  const keep = on("frame") && cinematic(); // the frame keeps the wiring on show; otherwise it fades once its job is done
  wires.classList.toggle("keep", keep);
  wires.classList.add("live");
  const draw = (el: SVGPathElement, delay: number, dur: number): Animation =>
    el.animate([{ strokeDasharray: "1 1", strokeDashoffset: 1 }, { strokeDasharray: "1 1", strokeDashoffset: 0 }], { duration: Math.max(40, dur), delay, easing: "linear", fill: "backwards" });
  for (const s of segs) draw(s.el, (s.at / WIRE_SPEED) * 1000, (s.len / WIRE_SPEED) * 1000);
  wires.querySelectorAll<SVGCircleElement>(".node").forEach((n) => n.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 200, delay: 120, fill: "backwards" }));

  const anims: Animation[] = [];
  let i = 0;
  for (const tile of tiles) {
    const tap = taps.find((t) => t.tile === tile);
    const start = tap ? (tap.at / WIRE_SPEED) * 1000 : 120 + 60 * i++; // no wire to it (it sits apart): simply in turn
    let show = start;
    if (tap && !tile.classList.contains("bare")) {
      for (const dd of outline(tile, tap.x, tap.y)) {
        const p = svg("path", { class: "outline", d: dd, pathLength: 1 }, wires);
        draw(p, start, OUTLINE_MS);
        p.animate([{ opacity: 1 }, { opacity: 0 }], { duration: 260, delay: start + OUTLINE_MS + 60, fill: "forwards" }).finished.then(() => p.remove(), () => undefined);
      }
      show = start + OUTLINE_MS - 70;
    }
    // the label resolves out of noise, the contents flicker on like a tube catching
    const lbl = tile.querySelector<HTMLElement>(".lbl");
    if (lbl) {
      const name = lbl.dataset.name ?? (lbl.dataset.name = lbl.textContent ?? "");
      setTimeout(() => decode(lbl, name, 380), show);
    }
    anims.push(
      tile.animate(
        [
          { opacity: 0, offset: 0 },
          { opacity: 0.85, offset: 0.18 },
          { opacity: 0.25, offset: 0.34 },
          { opacity: 1, offset: 0.6 },
          { opacity: 0.7, offset: 0.72 },
          { opacity: 1, offset: 1 },
        ],
        { duration: SHOW_MS, delay: show, easing: "linear", fill: "backwards" },
      ),
    );
  }
  const total = Math.max(0, ...anims.map((a) => (a.effect?.getComputedTiming().endTime as number) ?? 0));
  return new Promise((resolve) =>
    setTimeout(() => {
      if (!keep) wires.classList.remove("live");
      resolve();
    }, total + 230), // the last outline is still fading into its instrument's own border for a moment after that
  );
}

/** A dash of light runs from the reactor along the wiring to one instrument (frame on, full interface, now and then). */
function pulse(): void {
  if (!on("frame") || !cinematic() || !segs.length || document.hidden || document.body.classList.contains("switching")) return;
  const s = segs[Math.floor(Math.random() * segs.length)];
  const k = Math.min(0.5, 18 / Math.max(18, s.len)); // the dash is ~18 px long, whatever the segment's length
  const p = svg("path", { class: "pulse", d: s.el.getAttribute("d")!, pathLength: 1 }, wires);
  p.animate([{ strokeDasharray: `${k} 2`, strokeDashoffset: k }, { strokeDasharray: `${k} 2`, strokeDashoffset: -1 }], { duration: Math.max(260, (s.len / 620) * 1000), easing: "linear" }).finished.then(() => p.remove(), () => p.remove());
}

// ------------------------------------------------------------------------------------------------ shockwave
const SHOCK = 512; // the ring is one small texture, scaled up by the compositor: a soft front that thickens as it travels
/** A ring of light bursts from the reactor (its outline) and runs out to `reach` × its radius, fading.
 *  Returns how long that takes, in ms. */
export function shockwave(reach = 4.2): number {
  const d = reactorDisc(hud);
  shock.style.left = `${d.cx - SHOCK / 2}px`;
  shock.style.top = `${d.cy - SHOCK / 2}px`;
  const k = d.r / (SHOCK / 2);
  shock.animate(
    [
      { transform: `scale(${(0.92 * k).toFixed(3)})`, opacity: 0.95 },
      { transform: `scale(${(reach * k).toFixed(3)})`, opacity: 0 },
    ],
    { duration: 520 + 70 * reach, easing: "cubic-bezier(.16,.6,.3,1)" },
  );
  return 520 + 70 * reach;
}

// ------------------------------------------------------------------------------------------------ text
const GLYPHS = "▚▞▙▟▛▜░▒#/\\<>+=-01";
const decoding = new WeakMap<HTMLElement, number>();
/** Set `el`'s text to `text`, resolving it left to right out of scrambled glyphs (plain assignment when details are off). */
export function decode(el: HTMLElement, text: string, ms = 300): void {
  const token = (decoding.get(el) ?? 0) + 1;
  decoding.set(el, token);
  if (!on("details") || document.hidden || !text) {
    el.textContent = text;
    return;
  }
  const t0 = performance.now();
  const step = (now: number): void => {
    if (decoding.get(el) !== token) return;
    const p = Math.min(1, (now - t0) / ms);
    const solved = Math.floor(p * text.length);
    let out = text.slice(0, solved);
    for (let i = solved; i < text.length; i++) out += text[i] === " " ? " " : GLYPHS[Math.floor(Math.random() * GLYPHS.length)];
    el.textContent = out;
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

// ------------------------------------------------------------------------------------------------ wiring it up
/** Re-fit the frame and the wiring to the current layout (after a mode switch, a resize, instruments toggled). */
export function layout(): void {
  if (!hud || document.body.classList.contains("switching")) return;
  buildWires();
  const show = on("frame") && cinematic();
  wires.classList.toggle("keep", show);
  wires.classList.toggle("live", show);
  frame.classList.toggle("live", show);
  layoutFrame();
}

/** Rehearsal at start-up (see fx.css `.warm`): everything this module animates plays once, all but invisible. */
function warm(): void {
  frame.classList.add("warm");
  wires.classList.add("warm");
  const o = hud.getBoundingClientRect();
  const dash = [{ strokeDasharray: "1 1", strokeDashoffset: 1 }, { strokeDasharray: "1 1", strokeDashoffset: 0 }];
  const dummies = [
    svg("path", { class: "wire", d: `M0,${o.height / 2} H${o.width}`, pathLength: 1 }, wires),
    svg("path", { class: "outline", d: "M10,10 H200 V140 H10 Z", pathLength: 1 }, wires),
    svg("path", { class: "pulse", d: `M${o.width / 2},0 V${o.height}`, pathLength: 1 }, wires),
  ];
  for (const p of dummies) p.animate(dash, { duration: 500 });
  bezel.querySelectorAll<SVGPathElement>(".bracket").forEach((p) => p.animate(dash, { duration: 500 }));
  shock.style.left = shock.style.top = "0px";
  shock.animate([{ transform: "scale(0.4)", opacity: 0.02 }, { transform: "scale(1.6)", opacity: 0 }], { duration: 500 });
  setTimeout(() => {
    for (const p of dummies) p.remove();
    frame.classList.remove("warm");
    wires.classList.remove("warm");
  }, 620);
}

/** The reactor has landed in a new layout: the shockwave, and in the full interface the frame drawing itself.
 *  Returns how long (ms) the shockwave needs room for: the window must not mask itself to the HUD box before that. */
export function landed(): number {
  const c = cinematic();
  const ms = on("landing") ? shockwave(c ? 4.4 : document.body.classList.contains("panel") ? 2.6 : 1.7) : 0;
  if (c) requestAnimationFrame(() => requestAnimationFrame(frameIn)); // two frames on: after the shockwave and the first of the tracing
  return ms;
}

export function initFx(): void {
  hud = document.getElementById("hud")!;
  buildFrame();
  wires = svg("svg", { id: "fx-wires" }, hud);
  shock = div("fx-shock", hud);
  for (const t of hud.querySelectorAll(".tile")) t.appendChild(document.createElement("i")).className = "sheen"; // fx.css: a slow glint, `details`
  window.addEventListener("pointermove", trackPointer, { passive: true });
  window.addEventListener("resize", () => layout());
  pulseTimer ??= window.setInterval(pulse, 900);
  layout();
  warm();
}
