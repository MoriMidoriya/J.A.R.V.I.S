/** Animated layout changes: switching mode (compact ⇄ panel ⇄ cinematic) and moving to another corner.
 *
 *  The reactor is the anchor: it never disappears, it *flies* from where it is to where the new layout puts it.
 *  Everything else leaves first (shutter-wipe, in the old layout), then re-enters in the new layout one piece after
 *  another while the reactor is still travelling. Total ≈ 1.2 s.
 *
 *  With the `landing` effect the instruments wait for the reactor instead: when it lands, a shockwave runs out from
 *  it and each instrument is traced in by lines as the wave passes (fx.ts) — about half a second more, on purpose.
 *  With the `depth` effect the reactor banks into its flight (scene.ts setBank).
 *
 *  The flight is measured on the reactor *canvas* — a square, centred in its grid cell whatever the cell's shape
 *  (style.css) — not on the cell: the cells differ in aspect (250² in the corner, 518×330 in the panel, ~1000×760 full
 *  screen), and flying the cell made the reactor start its flight shrunk and off to one side. And it is never scaled as
 *  a picture: CSS only *moves* the cell; the size change is drawn by the scene itself, frame by frame, inside a canvas
 *  pinned to the larger of the two sizes (scene.ts beginFlight). Position and zoom are both set from the scene's own
 *  frame callback, so they are always shown by the same frame.
 *
 *  The Qt window does not move or resize for any of this: it always covers the screen and merely masks itself down to
 *  the docked box while at rest (ui/window.py). It drops the mask before a switch and applies the new one when main.ts
 *  reports the page at rest again. (It used to *resize* around the animation; Chromium then painted the previous frame
 *  at the new window's top-left for ~50 ms — the reactor flashed up in the wrong place before every switch.) */

import { mark } from "./perf";

const OUT_MS = 200;
const FLIGHT_MS = 760;
const IN_MS = 460;
const STAGGER_MS = 40;
const IN_DELAY_MS = 150;
const GLIDE_MS = 460;
const MAX_STEP_MS = 34; // the flight advances by at most this much per drawn frame (two frames at 60 Hz)
const EASE_IN = "cubic-bezier(.2,.8,.2,1)"; // pieces unfolding
const EASE_FLIGHT = [0.45, 0, 0.1, 1] as const; // the reactor: a soft launch, a long settle

/** The scene's side of a flight (scene.ts). */
export type Reactor = {
  beginFlight(side: number, zoom: number): void;
  setZoom(zoom: number): void;
  setBank(dx: number, dy: number, amount: number): void;
  endFlight(): void;
  surge(): void;
  land(): void;
  onFrame: ((now: number) => void) | null;
};

/** The optional effects around a landing (fx.ts), as main.ts hands them in. */
export type Effects = {
  /** Is the landing effect on? Then the instruments are left dark until the reactor is down and `trace` brings them in. */
  landing(): boolean;
  /** The reactor is down in its new place. Returns how many ms its landing effect plays outside the HUD box. */
  landed(): number;
  /** Bring these (invisible) instruments in; resolves when the last one is showing. */
  trace(tiles: HTMLElement[]): Promise<void>;
};

export type Options = {
  reactor: Reactor;
  /** Elements that are laid out but meant to be invisible in the target layout (e.g. the folded-away conversation
   *  of a resting compact HUD) — they are left alone instead of being revealed. */
  skip?: (el: HTMLElement) => boolean;
  /** Asked when the change is about to run: true = nothing is re-arranged inside the HUD box, it only moves (the
   *  panel going to another corner) — the whole box glides instead of being taken apart. */
  whole?: () => boolean;
  effects?: Effects;
};

let running: Promise<void> | null = null;

/** True while a layout change is running or queued. */
export function busy(): boolean {
  return running !== null;
}

/** Elements (other than the reactor) that are currently laid out, in DOM order. */
function parts(skip?: (el: HTMLElement) => boolean): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>("#head, .tile, #convo, #foot")).filter((el) => el.getClientRects().length > 0 && !skip?.(el));
}

function wipeOut(el: HTMLElement): Animation {
  return el.animate(
    [
      { opacity: 1, clipPath: "inset(0 0 0 0)" },
      { opacity: 0, clipPath: "inset(0 0 100% 0)" },
    ],
    { duration: OUT_MS, easing: "ease-in", fill: "forwards" },
  );
}

function wipeIn(el: HTMLElement, delay: number): Animation {
  return el.animate(
    [
      { opacity: 0, clipPath: "inset(0 100% 0 0)" },
      { opacity: 1, clipPath: "inset(0 -2% 0 0)" },
    ],
    { duration: IN_MS, delay, easing: EASE_IN, fill: "backwards" },
  );
}

const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));

/** Resolves when the animations have finished — or a little after they should have, whatever the browser did with
 *  them (a page that became hidden stops ticking animations; a layout change must never hang on that). */
function done(anims: Animation[], ms: number): Promise<unknown> {
  return Promise.race([Promise.all(anims.map((a) => a.finished.catch(() => undefined))), sleep(ms + 300)]);
}

/** cubic-bezier(x1, y1, x2, y2) as a function of time 0..1 (Newton on x, as browsers do). */
function bezier(x1: number, y1: number, x2: number, y2: number): (t: number) => number {
  const cx = 3 * x1;
  const bx = 3 * (x2 - x1) - cx;
  const ax = 1 - cx - bx;
  const cy = 3 * y1;
  const by = 3 * (y2 - y1) - cy;
  const ay = 1 - cy - by;
  return (t) => {
    if (t <= 0) return 0;
    if (t >= 1) return 1;
    let u = t;
    for (let i = 0; i < 8; i++) {
      const d = (3 * ax * u + 2 * bx) * u + cx;
      if (Math.abs(d) < 1e-6) break;
      u -= (((ax * u + bx) * u + cx) * u - t) / d;
    }
    u = Math.min(1, Math.max(0, u));
    return ((ay * u + by) * u + cy) * u;
  };
}
const flightEase = bezier(...EASE_FLIGHT);

type Disc = { cx: number; cy: number; side: number };

function disc(): Disc {
  const r = document.getElementById("scene")!.getBoundingClientRect();
  return { cx: r.left + r.width / 2, cy: r.top + r.height / 2, side: r.width };
}

/** Fly the reactor from where it was (`from`, measured in the old layout) to where the layout now puts it. */
function fly(reactor: Reactor, from: Disc, to: Disc): Promise<void> {
  if (!(from.side > 0 && to.side > 0)) return Promise.resolve();
  const dx = from.cx - to.cx;
  const dy = from.cy - to.cy;
  if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5 && Math.abs(from.side - to.side) < 0.5) return Promise.resolve();
  const cell = document.getElementById("reactor")!;
  const big = Math.max(from.side, to.side);
  const grow = Math.log(to.side / from.side); // the size changes geometrically: equal ratios in equal (eased) time
  const place = (p: number): void => {
    cell.style.transform = `translate(${dx * (1 - p)}px, ${dy * (1 - p)}px)`;
    reactor.setZoom((from.side * Math.exp(grow * p)) / big);
    reactor.setBank(-dx, -dy, Math.sin(Math.PI * p)); // leaning into the turn, level again on landing
  };
  return new Promise((resolve) => {
    let elapsed = 0;
    let last = 0;
    let over = false;
    const finish = (): void => {
      if (over) return;
      over = true;
      cell.style.transform = "";
      reactor.endFlight(); // also clears onFrame
      mark("flight: landed");
      resolve();
    };
    place(0);
    reactor.beginFlight(big, from.side / big); // drawn at once: this frame shows the reactor exactly where and as big as it was
    reactor.onFrame = (now) => {
      // The flight's clock starts with the first frame drawn after the layout change and never advances by more than
      // MAX_STEP_MS per frame: if the browser stalls (a new layout has a lot to lay out and rasterise) the reactor
      // pauses with it instead of turning up most of the way there.
      if (last) elapsed += Math.min(now - last, MAX_STEP_MS);
      else mark("flight: first frame");
      last = now;
      if (elapsed >= FLIGHT_MS) finish();
      else place(flightEase(elapsed / FLIGHT_MS));
    };
    setTimeout(finish, FLIGHT_MS + 1500); // frames stopped coming (the window was hidden mid-flight): land anyway
  });
}

/** Take the layout apart, change it, put it together again around the flying reactor. */
async function rearrange(apply: () => void, opts: Options): Promise<void> {
  const body = document.body;
  let dark: Animation[] = []; // instruments held invisible until they are traced in (the landing effect)
  body.classList.add("switching", "leaving"); // leaving: the panel's frame fades out in place (style.css)
  try {
    // 1. everything but the reactor leaves, in the current layout
    mark("switch: start");
    opts.reactor.surge();
    const outs = parts(opts.skip).map(wipeOut);
    await done(outs, OUT_MS);
    mark("switch: old layout gone");

    // 2. the new layout — with the reactor still drawn where it was
    const from = disc();
    apply();
    body.classList.remove("leaving");
    outs.forEach((a) => a.cancel()); // release the forward-fill so the elements can be shown again
    const to = disc();
    mark("switch: new layout applied");
    const flight = fly(opts.reactor, from, to);
    mark("switch: flight set up");

    // 3. its pieces unfold one after another while the reactor is travelling — except, with the landing effect, the
    //    instruments: they stay dark until the reactor is down and are then traced in from it
    const fx = opts.effects;
    const all = parts(opts.skip);
    const tiles = fx?.landing() ? all.filter((el) => el.classList.contains("tile")) : [];
    dark = tiles.map((el) => el.animate([{ opacity: 0 }, { opacity: 0 }], { duration: 1, fill: "forwards" }));
    // into the corner the reactor flies straight across where the conversation unfolds: let it pass first
    const wait = document.body.classList.contains("compact") ? FLIGHT_MS * 0.55 : IN_DELAY_MS;
    const ins = all.filter((el) => !tiles.includes(el)).map((el, i) => wipeIn(el, wait + i * STAGGER_MS));
    const unfolded = done(ins, wait + ins.length * STAGGER_MS + IN_MS);
    await flight;
    if (fx?.landing()) opts.reactor.land();
    const shock = sleep(fx?.landed() ?? 0); // the shockwave leaves at once …
    await Promise.race([new Promise((r) => requestAnimationFrame(r)), sleep(60)]); // … and the tracing starts a frame later: one thing per frame
    const traced = tiles.length && fx ? fx.trace(tiles) : Promise.resolve();
    dark.forEach((a) => a.cancel()); // trace() holds them at its own first keyframe from here on
    await Promise.all([unfolded, shock, Promise.race([traced, sleep(2500)])]);
    mark("switch: done");
  } finally {
    dark.forEach((a) => a.cancel()); // whatever happened, never leave an instrument invisible
    opts.reactor.endFlight();
    body.classList.remove("switching", "leaving");
  }
}

/** Move the whole HUD box to wherever the changed layout puts it, contents and all. */
async function glide(apply: () => void): Promise<void> {
  const hud = document.getElementById("hud")!;
  const first = hud.getBoundingClientRect();
  apply();
  const last = hud.getBoundingClientRect();
  const dx = first.left - last.left;
  const dy = first.top - last.top;
  if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) return;
  document.body.classList.add("switching");
  try {
    await done([hud.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], { duration: GLIDE_MS, easing: `cubic-bezier(${EASE_FLIGHT.join(",")})` })], GLIDE_MS);
  } finally {
    document.body.classList.remove("switching");
  }
}

/**
 * Change the layout with an animation.
 * @param apply  makes the change, synchronously (body classes, tile placement, …)
 * Changes are serialised: a second one waits for the first to finish rather than fighting it. A hidden page (the
 * window is auto-hidden, or a background tab) gets the change at once — nobody is watching, and its animations would
 * not tick anyway.
 */
export function relayout(apply: () => void, opts: Options): Promise<void> {
  const run = async (): Promise<void> => {
    if (document.hidden) apply();
    else if (opts.whole?.()) await glide(apply);
    else await rearrange(apply, opts);
  };
  const next = (running ?? Promise.resolve()).then(run, run);
  running = next;
  return next.finally(() => {
    if (running === next) running = null;
  });
}
