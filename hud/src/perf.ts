/** Frame-timing log for chasing animation hitches (?perf=1; the Qt window adds it when JARVIS_HUD_PERF=1 is set, and
 *  the lines land in logs/hud.log at DEBUG level via the page's console).
 *
 *  Two views of the same thing: the gap between consecutive requestAnimationFrame callbacks (what the eye gets), and
 *  Chromium's long-animation-frame entries, which say where a slow frame's time went (script, style + layout, the
 *  rest of rendering). `mark()` drops a labelled timestamp into the same log, e.g. the phases of a mode switch. */

const t0 = performance.now();
let on = false;
const ms = (v: number): string => `${Math.round(v)} ms`;

export function mark(label: string): void {
  if (on) console.log(`[perf] ${Math.round(performance.now() - t0)}  ${label}`);
}

export function watchFrames(slow = 25): void {
  on = true;
  let last = performance.now();
  const tick = (now: number): void => {
    if (now - last > slow) console.log(`[perf] ${Math.round(now - t0)}  frame gap ${ms(now - last)}${document.body.classList.contains("switching") ? "  (switching)" : ""}`);
    last = now;
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
  try {
    type Script = { invoker?: string; name?: string; duration: number; sourceFunctionName?: string };
    type Frame = PerformanceEntry & { renderStart: number; styleAndLayoutStart: number; blockingDuration: number; scripts?: Script[] };
    new PerformanceObserver((list) => {
      for (const e of list.getEntries() as Frame[]) {
        const end = e.startTime + e.duration;
        const scripts = (e.scripts ?? []).map((s) => `${s.sourceFunctionName || s.invoker || s.name || "?"} ${ms(s.duration)}`).join(", ");
        console.log(`[perf] ${Math.round(e.startTime - t0)}  long frame ${ms(e.duration)}: before render ${ms(e.renderStart - e.startTime)}, rAF+observers ${ms(e.styleAndLayoutStart - e.renderStart)}, style+layout ${ms(end - e.styleAndLayoutStart)}  [${scripts}]`);
      }
    }).observe({ type: "long-animation-frame", buffered: true });
  } catch {
    /* not supported by this engine: the frame gaps above still tell the story */
  }
}
