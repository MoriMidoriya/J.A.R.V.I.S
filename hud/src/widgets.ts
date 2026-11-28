/** Side instruments — small canvas-2D tiles around the reactor (panel/cinematic modes), in the style of the reference:
 *  thin lines, mono labels, lots of ticks.
 *
 *   wave      AUDIO I/O   rolling level graph (Jarvis = accent, you = amber) + mirrored waveform
 *   spectrum  SPECTRUM    24 bands with falling peak caps (whichever source is live)
 *   system    SYSTEM      CPU / MEM / GPU / VRAM arc gauges (with temperatures), network rate + trace, battery
 *   radar     TELEMETRY   pentagon radar of CPU, MEM, VRAM, NET, AUDIO
 *   clock     CHRONO      radar clock + date
 *   globe     UPLINK      wireframe globe (decoration)
 *   load      LOAD        CPU / MEM / GPU over the last three minutes + one bar per logical core
 *   hardware  HARDWARE    GPU and CPU temperature, GPU power draw, drives, uptime
 *   pipeline  PIPELINE    last turn's latencies STT / LLM / TTS / TOTAL under a ruler
 *
 *  One requestAnimationFrame loop (30 fps) draws every tile that currently has a size (display:none → skipped).
 *  The numbers come from the backend every 2 s (system.stats, jarvis/sysstats.py); needles and bars ease towards
 *  them, so nothing jumps. What a machine cannot report (no NVIDIA GPU, no thermal zone …) shows as a dash.
 */

import type { JarvisState, SystemStats } from "./ws";

export type Kind = "wave" | "spectrum" | "system" | "radar" | "clock" | "globe" | "load" | "hardware" | "pipeline";
export type Latency = { stt_ms: number | null; llm_first_token_ms: number | null; tts_first_audio_ms: number | null; total_ms: number | null };

const HIST = 180;
const STAT_HIST = 90; // system.stats samples kept for the traces: 90 × 2 s = three minutes
const N_BANDS = 24;
const MONO = '"Cascadia Code", Consolas, monospace';
const TAU = Math.PI * 2;

class Surface {
  ctx: CanvasRenderingContext2D;
  w = 0;
  h = 0;
  constructor(public el: HTMLCanvasElement) {
    this.ctx = el.getContext("2d")!;
    new ResizeObserver(() => this.fit()).observe(el);
    this.fit();
  }
  fit(): void {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.w = this.el.clientWidth;
    this.h = this.el.clientHeight;
    this.el.width = Math.max(1, Math.round(this.w * dpr));
    this.el.height = Math.max(1, Math.round(this.h * dpr));
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
}

/** Fixed-length history of a number that arrives every couple of seconds. */
class Trace {
  private buf = new Float32Array(STAT_HIST);
  private head = 0;
  count = 0;
  push(v: number): void {
    this.buf[this.head] = v;
    this.head = (this.head + 1) % STAT_HIST;
    if (this.count < STAT_HIST) this.count++;
  }
  /** i = 0 is the oldest sample kept, count - 1 the newest. */
  at(i: number): number {
    return this.buf[(this.head - this.count + i + STAT_HIST * 2) % STAT_HIST];
  }
}

const RED = "255,90,90";
const TEMP_LO = 30; // °C range of the temperature history graph
const TEMP_HI = 100;
const fmtGb = (g: number): string => (g >= 1000 ? `${(g / 1000).toFixed(1)}T` : `${Math.round(g)}G`);
function fmtUptime(sec: number): string {
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return d > 0 ? `${d}d ${h}h` : h > 0 ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}

function rgb(hex: string): string {
  const n = parseInt(hex.replace("#", ""), 16);
  return `${(n >> 16) & 255},${(n >> 8) & 255},${n & 255}`;
}

export class Instruments {
  private items: { kind: Kind; sf: Surface }[] = [];
  private histOut = new Float32Array(HIST);
  private histMic = new Float32Array(HIST);
  private head = 0;
  private curOut = 0;
  private curMic = 0;
  private bands = new Float32Array(N_BANDS);
  private shown = new Float32Array(N_BANDS);
  private peaks = new Float32Array(N_BANDS);
  private bandsAt = 0;
  private stats: SystemStats | null = null;
  private tCpu = new Trace();
  private tMem = new Trace();
  private tGpu = new Trace();
  private tNet = new Trace();
  private tGpuT = new Trace(); // temperatures, 0..1 over TEMP_LO..TEMP_HI
  private tCpuT = new Trace();
  private eased = new Map<string, number>(); // what the needles and bars currently show (they glide to each new sample)
  private peakW = 60; // GPU power gauge: full scale = the highest draw seen (at least 60 W)
  private lat: Latency | null = null;
  private state: JarvisState = "booting";
  private acc = rgb("#34e4f5");
  private amber = rgb("#ffb648");
  private last = 0;
  private spots: [number, number][] = [];

  constructor(root: ParentNode = document) {
    root.querySelectorAll<HTMLCanvasElement>("canvas[data-inst]").forEach((c) => this.items.push({ kind: c.dataset.inst as Kind, sf: new Surface(c) }));
    let s = 7;
    const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647);
    for (let i = 0; i < 14; i++) this.spots.push([rnd() * TAU, (rnd() - 0.5) * 2.4]);
    requestAnimationFrame(this.tick);
  }

  // ---- feeds -------------------------------------------------------------------------------
  pushLevel(source: "out" | "mic", v: number): void {
    if (source === "out") this.curOut = v;
    else this.curMic = v;
  }
  setSpectrum(source: "out" | "mic", b: number[]): void {
    // whichever source is live wins; the mic is silent while Jarvis speaks and vice versa
    if (source === "mic" && this.state !== "listening" && this.state !== "confirming") return;
    for (let i = 0; i < N_BANDS; i++) this.bands[i] = b[i] ?? 0;
    this.bandsAt = performance.now();
  }
  setStats(s: SystemStats): void {
    this.stats = s;
    this.tCpu.push(s.cpu_pct);
    this.tMem.push(s.mem_pct);
    if (s.gpu_pct != null) this.tGpu.push(s.gpu_pct);
    this.tNet.push(Math.min(1, Math.log10(1 + s.net_up_kbps + s.net_down_kbps) / 5)); // log scale: 100 Mbit/s = full
    if (s.gpu_power_w != null) this.peakW = Math.max(this.peakW, s.gpu_power_w);
    const norm = (t: number): number => Math.min(1, Math.max(0, (t - TEMP_LO) / (TEMP_HI - TEMP_LO)));
    if (s.gpu_temp_c != null) this.tGpuT.push(norm(s.gpu_temp_c));
    if (s.cpu_temp_c != null) this.tCpuT.push(norm(s.cpu_temp_c));
  }
  setLatency(l: Latency): void {
    this.lat = l;
  }
  setState(s: JarvisState): void {
    this.state = s;
  }
  setAccent(hex: string): void {
    this.acc = rgb(hex);
  }

  // ---- loop --------------------------------------------------------------------------------
  private tick = (now: number): void => {
    requestAnimationFrame(this.tick);
    if (document.hidden || now - this.last < 32) return;
    this.last = now;
    const t = now / 1000;
    // sample the levels at the draw rate so both traces share one time axis
    this.histOut[this.head] = this.curOut;
    this.histMic[this.head] = this.curMic;
    this.head = (this.head + 1) % HIST;
    const stale = now - this.bandsAt > 350;
    for (let i = 0; i < N_BANDS; i++) {
      const target = stale ? 0 : this.bands[i];
      this.shown[i] += (target - this.shown[i]) * (target > this.shown[i] ? 0.6 : 0.18);
      this.peaks[i] = Math.max(this.shown[i], this.peaks[i] - 0.012);
    }
    for (const it of this.items) {
      const { sf } = it;
      // too small to be a real tile (the first frame can see a stale size from before the mode class was applied —
      // ResizeObserver delivers after rAF; the smallest laid-out tile is the panel's 118 px row)
      if (sf.w < 60 || sf.h < 60) continue;
      const ctx = sf.ctx;
      ctx.clearRect(0, 0, sf.w, sf.h);
      ctx.lineWidth = 1;
      switch (it.kind) {
        case "wave": this.wave(ctx, sf.w, sf.h); break;
        case "spectrum": this.spectrum(ctx, sf.w, sf.h); break;
        case "system": this.system(ctx, sf.w, sf.h); break;
        case "radar": this.radar(ctx, sf.w, sf.h, t); break;
        case "clock": this.clock(ctx, sf.w, sf.h); break;
        case "globe": this.globe(ctx, sf.w, sf.h, t); break;
        case "load": this.load(ctx, sf.w, sf.h); break;
        case "hardware": this.hardware(ctx, sf.w, sf.h); break;
        case "pipeline": this.pipeline(ctx, sf.w, sf.h); break;
      }
    }
  };

  // ---- helpers -----------------------------------------------------------------------------
  private text(ctx: CanvasRenderingContext2D, s: string, x: number, y: number, size = 9, align: CanvasTextAlign = "left", color = `rgba(${this.acc},0.75)`): void {
    ctx.font = `${size}px ${MONO}`;
    ctx.textAlign = align;
    ctx.textBaseline = "middle";
    ctx.fillStyle = color;
    ctx.fillText(s, x, y);
  }
  private hist(src: Float32Array, i: number): number {
    return src[(this.head + i) % HIST];
  }
  /** The displayed value of `key`, moved a step towards `target` (called once per drawn frame). */
  private ease(key: string, target: number): number {
    const cur = this.eased.get(key);
    const next = cur === undefined ? target : cur + (target - cur) * 0.12;
    this.eased.set(key, next);
    return next;
  }
  /** Line graph of a trace (filled underneath unless `fill` is false), newest sample at the right edge; `max` = full scale. */
  private spark(ctx: CanvasRenderingContext2D, tr: Trace, x: number, y: number, w: number, h: number, max: number, col = this.acc, fill = true): void {
    ctx.strokeStyle = `rgba(${this.acc},0.14)`;
    ctx.beginPath();
    ctx.moveTo(x, Math.round(y + h) + 0.5);
    ctx.lineTo(x + w, Math.round(y + h) + 0.5);
    ctx.stroke();
    if (tr.count < 2) return;
    const dx = w / (STAT_HIST - 1);
    const x0 = x + w - (tr.count - 1) * dx;
    ctx.beginPath();
    for (let i = 0; i < tr.count; i++) {
      const py = y + h - h * Math.min(1, Math.max(0, tr.at(i) / max));
      if (i === 0) ctx.moveTo(x0, py);
      else ctx.lineTo(x0 + i * dx, py);
    }
    ctx.strokeStyle = `rgba(${col},0.9)`;
    ctx.stroke();
    if (!fill) return;
    ctx.lineTo(x + w, y + h);
    ctx.lineTo(x0, y + h);
    ctx.closePath();
    ctx.fillStyle = `rgba(${col},0.13)`;
    ctx.fill();
  }

  // ---- tiles -------------------------------------------------------------------------------
  private wave(ctx: CanvasRenderingContext2D, w: number, h: number): void {
    const top = 14;
    const split = top + (h - top) * 0.52;
    const gh = split - top - 6;
    ctx.strokeStyle = `rgba(${this.acc},0.12)`;
    for (const f of [0.25, 0.5, 0.75]) {
      const y = Math.round(top + gh * f) + 0.5;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }
    const trace = (src: Float32Array, col: string, fill: boolean) => {
      ctx.beginPath();
      for (let i = 0; i < HIST; i++) {
        const x = (i / (HIST - 1)) * w;
        const y = top + gh * (1 - Math.min(1, this.hist(src, i)));
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = `rgba(${col},0.9)`;
      ctx.stroke();
      if (fill) {
        ctx.lineTo(w, top + gh);
        ctx.lineTo(0, top + gh);
        ctx.closePath();
        ctx.fillStyle = `rgba(${col},0.1)`;
        ctx.fill();
      }
    };
    trace(this.histMic, this.amber, false);
    trace(this.histOut, this.acc, true);
    // mirrored waveform
    const mid = split + (h - split) / 2;
    const amp = (h - split) / 2 - 4;
    const step = 3;
    for (let x = 0; x < w; x += step) {
      const i = Math.floor((x / w) * HIST);
      const o = this.hist(this.histOut, i);
      const m = this.hist(this.histMic, i);
      const v = Math.max(o, m, 0.03);
      const hh = amp * Math.min(1, v) * (0.75 + 0.25 * Math.sin(i * 1.7));
      ctx.fillStyle = m > o ? `rgba(${this.amber},0.85)` : `rgba(${this.acc},0.85)`;
      ctx.fillRect(x, mid - hh, 1.5, hh * 2);
    }
    ctx.strokeStyle = `rgba(${this.acc},0.25)`;
    ctx.beginPath();
    ctx.moveTo(0, Math.round(mid) + 0.5);
    ctx.lineTo(w, Math.round(mid) + 0.5);
    ctx.stroke();
    this.text(ctx, "OUT", w - 4, top + 4, 8, "right");
    this.text(ctx, "MIC", w - 26, top + 4, 8, "right", `rgba(${this.amber},0.8)`);
  }

  private spectrum(ctx: CanvasRenderingContext2D, w: number, h: number): void {
    const top = 16;
    const bottom = h - 12;
    const bw = (w - 6) / N_BANDS;
    for (let i = 0; i < N_BANDS; i++) {
      const x = 3 + i * bw;
      const v = this.shown[i];
      const y = bottom - (bottom - top) * v;
      const g = ctx.createLinearGradient(0, bottom, 0, top);
      g.addColorStop(0, `rgba(${this.acc},0.35)`);
      g.addColorStop(1, `rgba(${this.acc},0.95)`);
      ctx.fillStyle = g;
      ctx.fillRect(x + 1, y, bw - 2, bottom - y);
      const py = bottom - (bottom - top) * this.peaks[i];
      ctx.fillStyle = `rgba(${this.acc},0.9)`;
      ctx.fillRect(x + 1, py - 1, bw - 2, 1.5);
      // faint ladder
      ctx.fillStyle = `rgba(${this.acc},0.08)`;
      for (let yy = bottom - 6; yy > top; yy -= 6) ctx.fillRect(x + 1, yy, bw - 2, 1);
    }
    ctx.strokeStyle = `rgba(${this.acc},0.35)`;
    ctx.beginPath();
    ctx.moveTo(0, bottom + 0.5);
    ctx.lineTo(w, bottom + 0.5);
    ctx.stroke();
    this.text(ctx, "80 Hz", 3, h - 5, 8);
    this.text(ctx, "1k", w / 2, h - 5, 8, "center");
    this.text(ctx, "8 kHz", w - 3, h - 5, 8, "right");
  }

  /** Arc gauge. `v` 0..1 (null = unknown → a dash); `key` names it for the easing; `text` replaces the percentage
   *  in the middle, `col` the arc colour (default: accent, red above 90 %). */
  private gauge(ctx: CanvasRenderingContext2D, cx: number, cy: number, r: number, v: number | null, label: string, sub: string | undefined, key: string, text?: string, col?: string): void {
    const a0 = Math.PI * 0.75;
    const span = Math.PI * 1.5;
    ctx.lineWidth = 3;
    ctx.lineCap = "butt";
    ctx.strokeStyle = `rgba(${this.acc},0.15)`;
    ctx.beginPath();
    ctx.arc(cx, cy, r, a0, a0 + span);
    ctx.stroke();
    if (v != null) {
      const shown = this.ease(key, Math.min(1, Math.max(0, v)));
      ctx.strokeStyle = `rgba(${col ?? (v > 0.9 ? RED : this.acc)},0.92)`;
      ctx.beginPath();
      ctx.arc(cx, cy, r, a0, a0 + span * shown);
      ctx.stroke();
    }
    ctx.lineWidth = 1;
    for (let i = 0; i <= 10; i++) {
      const a = a0 + (span * i) / 10;
      ctx.strokeStyle = `rgba(${this.acc},0.35)`;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * (r + 5), cy + Math.sin(a) * (r + 5));
      ctx.lineTo(cx + Math.cos(a) * (r + (i % 5 === 0 ? 9 : 7)), cy + Math.sin(a) * (r + (i % 5 === 0 ? 9 : 7)));
      ctx.stroke();
    }
    const size = r < 15 ? 8 : r < 20 ? 9.5 : 11; // the figure has to fit inside the ring
    this.text(ctx, v == null ? "—" : (text ?? `${Math.round(v * 100)}%`), cx, cy - 1, size, "center", `rgba(${v != null && col ? col : this.acc},0.95)`);
    this.text(ctx, label, cx, cy + r + 14, 8, "center");
    if (sub) this.text(ctx, sub, cx, cy + r + 24, 8, "center", `rgba(${this.acc},0.5)`);
  }

  /** Colour for a temperature: accent, amber from `warm` °C, red from `hot` °C. */
  private heat(t: number | null | undefined, warm: number, hot: number): string {
    return t == null || t < warm ? this.acc : t < hot ? this.amber : RED;
  }

  private system(ctx: CanvasRenderingContext2D, w: number, h: number): void {
    const s = this.stats;
    const gpu = s?.gpu_pct != null && w >= 250; // a fourth gauge where there is room for it (cinematic)
    const n = gpu ? 4 : 3;
    const cw = w / n;
    const r = Math.max(2, Math.min(cw / 2 - 14, (h - 52) / 2 - 10, 26));
    const cy = 16 + r + 6;
    const vram = s?.vram_used_gb != null && s.vram_total_gb ? s.vram_used_gb / s.vram_total_gb : null;
    const deg = (t: number | null | undefined): string | undefined => (t == null ? undefined : `${Math.round(t)}°C`);
    let i = 0.5;
    this.gauge(ctx, cw * i++, cy, r, s ? s.cpu_pct / 100 : null, "CPU", deg(s?.cpu_temp_c), "sys.cpu");
    this.gauge(ctx, cw * i++, cy, r, s ? s.mem_pct / 100 : null, "MEM", s?.mem_used_gb != null && s.mem_total_gb ? `${s.mem_used_gb.toFixed(0)}/${s.mem_total_gb.toFixed(0)}G` : undefined, "sys.mem");
    if (gpu) this.gauge(ctx, cw * i++, cy, r, s!.gpu_pct! / 100, "GPU", deg(s?.gpu_temp_c), "sys.gpu");
    this.gauge(ctx, cw * i++, cy, r, vram, "VRAM", s?.vram_used_gb != null ? `${s.vram_used_gb.toFixed(1)}/${s.vram_total_gb?.toFixed(0)}G` : undefined, "sys.vram");
    const y = cy + r + 38;
    if (y < h - 4 && s) {
      const fmt = (k: number) => (k >= 1000 ? `${(k / 1000).toFixed(1)}M` : `${Math.round(k)}k`);
      this.text(ctx, `NET ▲ ${fmt(s.net_up_kbps)}  ▼ ${fmt(s.net_down_kbps)}`, 6, y, 8);
      if (s.battery_pct != null) this.text(ctx, `BAT ${s.battery_pct}%${s.plugged ? " ⚡" : ""}`, w - 6, y, 8, "right");
      if (h - y > 34) this.spark(ctx, this.tNet, 6, y + 9, w - 12, h - y - 17, 1); // network activity, log scale
    }
  }

  private load(ctx: CanvasRenderingContext2D, w: number, h: number): void {
    const s = this.stats;
    const rows: [string, Trace, number | null][] = [
      ["CPU", this.tCpu, s ? s.cpu_pct : null],
      ["MEM", this.tMem, s ? s.mem_pct : null],
    ];
    if (!s || s.gpu_pct != null) rows.push(["GPU", this.tGpu, s?.gpu_pct ?? null]);
    const cores = s?.cpu_cores ?? [];
    const top = 18;
    const coreH = h >= 200 && cores.length > 1 ? 54 : 0;
    const rowH = (h - top - coreH - 4) / rows.length;
    rows.forEach(([name, tr, v], i) => {
      const y = top + i * rowH;
      const hot = v != null && v > 90;
      this.text(ctx, name, 8, y + 6, 8);
      this.text(ctx, v == null ? "—" : `${Math.round(v)}%`, w - 8, y + 6, 11, "right", `rgba(${hot ? RED : this.acc},0.95)`);
      this.spark(ctx, tr, 8, y + 14, w - 16, Math.max(4, rowH - 20), 100, hot ? RED : this.acc);
    });
    if (!coreH) return;
    // one bar per logical core
    const y0 = h - coreH + 6;
    const peak = Math.max(...cores);
    this.text(ctx, `CORES ×${cores.length}`, 8, y0 + 4, 8);
    this.text(ctx, `PEAK ${Math.round(peak)}%`, w - 8, y0 + 4, 8, "right", `rgba(${peak > 90 ? RED : this.acc},0.75)`);
    const base = h - 8;
    const bh = base - (y0 + 14);
    const pitch = (w - 16) / cores.length;
    const bw = Math.max(1, Math.min(12, pitch - 1.5));
    cores.forEach((c, i) => {
      const v = this.ease(`core${i}`, Math.min(1, c / 100));
      const x = 8 + i * pitch + (pitch - bw) / 2;
      ctx.fillStyle = `rgba(${this.acc},0.1)`;
      ctx.fillRect(x, base - bh, bw, bh);
      ctx.fillStyle = `rgba(${v > 0.9 ? RED : this.acc},${0.4 + 0.55 * v})`;
      ctx.fillRect(x, base - Math.max(1, bh * v), bw, Math.max(1, bh * v));
    });
  }

  private hardware(ctx: CanvasRenderingContext2D, w: number, h: number): void {
    const s = this.stats;
    const cw = w / 3;
    const r = Math.max(2, Math.min(cw / 2 - 14, (h - 52) / 2 - 10, 28));
    const cy = 16 + r + 6;
    const gt = s?.gpu_temp_c ?? null;
    const ct = s?.cpu_temp_c ?? null;
    const pw = s?.gpu_power_w ?? null;
    // temperatures on a 0–100 °C scale; laptops run their CPUs hotter than their GPUs before anything is wrong
    this.gauge(ctx, cw * 0.5, cy, r, gt == null ? null : gt / 100, "GPU °C", undefined, "hw.gpu", `${Math.round(gt ?? 0)}°`, this.heat(gt, 80, 87));
    this.gauge(ctx, cw * 1.5, cy, r, ct == null ? null : ct / 100, "CPU °C", undefined, "hw.cpu", `${Math.round(ct ?? 0)}°`, this.heat(ct, 88, 96));
    this.gauge(ctx, cw * 2.5, cy, r, pw == null ? null : pw / (this.peakW * 1.1), "GPU W", undefined, "hw.pw", `${Math.round(pw ?? 0)}`, this.acc);
    let y = cy + r + 32;
    if (s?.gpu_name && y < h - 6) {
      ctx.font = `8px ${MONO}`;
      let name = s.gpu_name.toUpperCase();
      while (name.length > 6 && ctx.measureText(name).width > w - 16) name = name.slice(0, -2);
      this.text(ctx, name, w / 2, y, 8, "center", `rgba(${this.acc},0.5)`);
      y += 18;
    }
    // drives: used share as a bar, free space in figures
    const foot = h - 12;
    for (const d of s?.disks ?? []) {
      if (y > foot - 16) break;
      const full = d.used_pct > 92;
      const x0 = 8 + 30;
      const x1 = w - 8 - 74;
      this.text(ctx, d.name, 8, y, 8);
      ctx.fillStyle = `rgba(${this.acc},0.12)`;
      ctx.fillRect(x0, y - 2, x1 - x0, 4);
      ctx.fillStyle = `rgba(${full ? RED : this.acc},0.8)`;
      ctx.fillRect(x0, y - 2, (x1 - x0) * this.ease(`disk.${d.name}`, Math.min(1, d.used_pct / 100)), 4);
      this.text(ctx, `${fmtGb(d.free_gb)} FREE`, w - 8, y, 8, "right", `rgba(${full ? RED : this.acc},0.8)`);
      y += 16;
    }
    // what is left above the footer: both temperatures over the last three minutes
    const gy = y + 8;
    const gh = foot - 16 - gy - 12;
    if (gh >= 28 && (this.tGpuT.count > 0 || this.tCpuT.count > 0)) {
      this.text(ctx, "TEMPERATURE", 8, gy, 8, "left", `rgba(${this.acc},0.6)`);
      if (this.tCpuT.count > 0) this.text(ctx, "CPU", w - 8, gy, 8, "right", `rgba(${this.amber},0.85)`);
      if (this.tGpuT.count > 0) this.text(ctx, "GPU", w - (this.tCpuT.count > 0 ? 34 : 8), gy, 8, "right", `rgba(${this.acc},0.85)`);
      const top = gy + 10;
      ctx.strokeStyle = `rgba(${this.acc},0.1)`;
      for (const t of [50, 70, 90]) {
        const ly = Math.round(top + gh * (1 - (t - TEMP_LO) / (TEMP_HI - TEMP_LO))) + 0.5;
        ctx.beginPath();
        ctx.moveTo(8, ly);
        ctx.lineTo(w - 8, ly);
        ctx.stroke();
        this.text(ctx, `${t}°`, 10, ly - 5, 7, "left", `rgba(${this.acc},0.35)`);
      }
      this.spark(ctx, this.tGpuT, 8, top, w - 16, gh, 1);
      this.spark(ctx, this.tCpuT, 8, top, w - 16, gh, 1, this.amber, false);
    }
    if (s && foot > cy + r + 30) {
      if (s.uptime_s != null) this.text(ctx, `UP ${fmtUptime(s.uptime_s)}`, 8, foot, 8, "left", `rgba(${this.acc},0.6)`);
      if (s.procs != null) this.text(ctx, `${s.procs} PROCESSES`, w - 8, foot, 8, "right", `rgba(${this.acc},0.6)`);
    }
  }

  private radar(ctx: CanvasRenderingContext2D, w: number, h: number, t: number): void {
    const cx = w / 2;
    const cy = 14 + (h - 14) / 2;
    const R = Math.max(2, Math.min(w, h - 14) / 2 - 18);
    const s = this.stats;
    const net = s ? Math.min(1, Math.log10(1 + s.net_up_kbps + s.net_down_kbps) / 4) : 0;
    const vram = s?.vram_used_gb != null && s.vram_total_gb ? s.vram_used_gb / s.vram_total_gb : 0;
    const audio = Math.max(this.curOut, this.curMic);
    const vals = [s ? s.cpu_pct / 100 : 0, s ? s.mem_pct / 100 : 0, vram, net, audio];
    const labels = ["CPU", "MEM", "VRAM", "NET", "AUDIO"];
    const pt = (i: number, f: number) => {
      const a = -Math.PI / 2 + (i / 5) * TAU;
      return [cx + Math.cos(a) * R * f, cy + Math.sin(a) * R * f] as const;
    };
    for (const f of [0.25, 0.5, 0.75, 1]) {
      ctx.strokeStyle = `rgba(${this.acc},${f === 1 ? 0.45 : 0.15})`;
      ctx.beginPath();
      for (let i = 0; i <= 5; i++) {
        const [x, y] = pt(i % 5, f);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }
    ctx.strokeStyle = `rgba(${this.acc},0.2)`;
    for (let i = 0; i < 5; i++) {
      const [x, y] = pt(i, 1);
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(x, y);
      ctx.stroke();
      const [lx, ly] = pt(i, 1.22);
      this.text(ctx, labels[i], lx, ly, 8, "center");
    }
    ctx.beginPath();
    for (let i = 0; i <= 5; i++) {
      const [x, y] = pt(i % 5, 0.08 + 0.92 * Math.min(1, vals[i % 5]));
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.fillStyle = `rgba(${this.acc},0.18)`;
    ctx.fill();
    ctx.strokeStyle = `rgba(${this.acc},0.9)`;
    ctx.stroke();
    for (let i = 0; i < 5; i++) {
      const [x, y] = pt(i, 0.08 + 0.92 * Math.min(1, vals[i]));
      ctx.fillStyle = `rgba(${this.acc},1)`;
      ctx.beginPath();
      ctx.arc(x, y, 2, 0, TAU);
      ctx.fill();
    }
    // sweep
    const a = (t * 0.8) % TAU;
    const g = ctx.createConicGradient(a, cx, cy);
    g.addColorStop(0, `rgba(${this.acc},0.25)`);
    g.addColorStop(0.25, `rgba(${this.acc},0)`);
    g.addColorStop(1, `rgba(${this.acc},0)`);
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, TAU);
    ctx.fill();
  }

  private clock(ctx: CanvasRenderingContext2D, w: number, h: number): void {
    const d = new Date();
    const cx = w / 2;
    const R = Math.max(2, Math.min(w / 2, (h - 36) / 2) - 8);
    const cy = 14 + R + 4;
    const sec = d.getSeconds() + d.getMilliseconds() / 1000;
    const min = d.getMinutes() + sec / 60;
    const hr = (d.getHours() % 12) + min / 60;
    for (let i = 0; i < 60; i++) {
      const a = (i / 60) * TAU;
      const long = i % 5 === 0;
      ctx.strokeStyle = `rgba(${this.acc},${long ? 0.8 : 0.3})`;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * (R - (long ? 7 : 4)), cy + Math.sin(a) * (R - (long ? 7 : 4)));
      ctx.lineTo(cx + Math.cos(a) * R, cy + Math.sin(a) * R);
      ctx.stroke();
    }
    ctx.strokeStyle = `rgba(${this.acc},0.35)`;
    ctx.beginPath();
    ctx.arc(cx, cy, R - 12, 0, TAU);
    ctx.stroke();
    const sa = -Math.PI / 2 + (sec / 60) * TAU;
    const g = ctx.createConicGradient(sa - Math.PI * 0.6, cx, cy);
    g.addColorStop(0, `rgba(${this.acc},0)`);
    g.addColorStop(0.3, `rgba(${this.acc},0.28)`);
    g.addColorStop(0.3001, `rgba(${this.acc},0)`);
    g.addColorStop(1, `rgba(${this.acc},0)`);
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(cx, cy, R - 13, 0, TAU);
    ctx.fill();
    const hand = (ang: number, len: number, width: number, alpha: number) => {
      ctx.lineWidth = width;
      ctx.lineCap = "round";
      ctx.strokeStyle = `rgba(${this.acc},${alpha})`;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(cx + Math.cos(ang) * len, cy + Math.sin(ang) * len);
      ctx.stroke();
    };
    hand(-Math.PI / 2 + (hr / 12) * TAU, R * 0.5, 2.5, 0.95);
    hand(-Math.PI / 2 + (min / 60) * TAU, R * 0.72, 1.5, 0.85);
    hand(sa, R - 14, 1, 0.9);
    ctx.lineWidth = 1;
    ctx.fillStyle = `rgba(${this.acc},1)`;
    ctx.beginPath();
    ctx.arc(cx, cy, 2.5, 0, TAU);
    ctx.fill();
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    const ss = String(d.getSeconds()).padStart(2, "0");
    this.text(ctx, `${hh}:${mm}:${ss}`, cx, cy + R + 14, 11, "center", `rgba(${this.acc},0.95)`);
    this.text(ctx, d.toLocaleDateString(undefined, { weekday: "short", day: "2-digit", month: "short" }).toUpperCase(), cx, cy + R + 26, 8, "center");
  }

  private globe(ctx: CanvasRenderingContext2D, w: number, h: number, t: number): void {
    const cx = w / 2;
    const cy = 14 + (h - 14) / 2;
    const R = Math.max(2, Math.min(w, h - 14) / 2 - 10);
    const rot = t * 0.22;
    const tilt = 0.4;
    const ct = Math.cos(tilt);
    const stl = Math.sin(tilt);
    const proj = (lon: number, lat: number): [number, number, number] => {
      const x = Math.cos(lat) * Math.sin(lon + rot);
      const y = Math.sin(lat);
      const z = Math.cos(lat) * Math.cos(lon + rot);
      return [cx + R * x, cy - R * (y * ct - z * stl), y * stl + z * ct];
    };
    const curve = (pts: [number, number, number][], front: boolean) => {
      ctx.strokeStyle = `rgba(${this.acc},${front ? 0.6 : 0.12})`;
      ctx.beginPath();
      let pen = false;
      for (const [x, y, z] of pts) {
        if (z > 0 === front) {
          if (pen) ctx.lineTo(x, y);
          else ctx.moveTo(x, y);
          pen = true;
        } else pen = false;
      }
      ctx.stroke();
    };
    const meridians: [number, number, number][][] = [];
    for (let m = 0; m < 12; m++) {
      const pts: [number, number, number][] = [];
      for (let i = 0; i <= 48; i++) pts.push(proj((m / 12) * Math.PI * 2, -Math.PI / 2 + (i / 48) * Math.PI));
      meridians.push(pts);
    }
    const parallels: [number, number, number][][] = [];
    for (let p = -60; p <= 60; p += 30) {
      const pts: [number, number, number][] = [];
      for (let i = 0; i <= 72; i++) pts.push(proj((i / 72) * TAU, (p / 180) * Math.PI));
      parallels.push(pts);
    }
    for (const back of [false, true]) {
      for (const m of meridians) curve(m, back);
      for (const p of parallels) curve(p, back);
    }
    ctx.strokeStyle = `rgba(${this.acc},0.8)`;
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, TAU);
    ctx.stroke();
    for (const [lon, lat] of this.spots) {
      const [x, y, z] = proj(lon, lat);
      if (z <= 0.05) continue;
      ctx.fillStyle = `rgba(${this.acc},${0.5 + 0.5 * z})`;
      ctx.beginPath();
      ctx.arc(x, y, 1.6 + z, 0, TAU);
      ctx.fill();
    }
    // orbit ring
    ctx.strokeStyle = `rgba(${this.acc},0.3)`;
    ctx.beginPath();
    ctx.ellipse(cx, cy, R + 7, (R + 7) * 0.32, -0.35, 0, TAU);
    ctx.stroke();
    const oa = t * 1.1;
    const ox = cx + Math.cos(oa) * (R + 7);
    const oy = cy + Math.sin(oa) * (R + 7) * 0.32;
    const rx = Math.cos(-0.35) * (ox - cx) - Math.sin(-0.35) * (oy - cy) + cx;
    const ry = Math.sin(-0.35) * (ox - cx) + Math.cos(-0.35) * (oy - cy) + cy;
    ctx.fillStyle = `rgba(${this.acc},1)`;
    ctx.beginPath();
    ctx.arc(rx, ry, 2, 0, TAU);
    ctx.fill();
  }

  private pipeline(ctx: CanvasRenderingContext2D, w: number, h: number): void {
    // ruler along the top edge
    ctx.strokeStyle = `rgba(${this.acc},0.5)`;
    ctx.beginPath();
    ctx.moveTo(0, 0.5);
    ctx.lineTo(w, 0.5);
    ctx.stroke();
    for (let x = 0, i = 0; x <= w; x += 8, i++) {
      const len = i % 10 === 0 ? 9 : i % 5 === 0 ? 6 : 3;
      ctx.strokeStyle = `rgba(${this.acc},${len > 3 ? 0.6 : 0.3})`;
      ctx.beginPath();
      ctx.moveTo(x + 0.5, 1);
      ctx.lineTo(x + 0.5, 1 + len);
      ctx.stroke();
    }
    const l = this.lat;
    const top = 22;
    if (!l) {
      this.text(ctx, "AWAITING FIRST TURN", w / 2, top + (h - top) / 2, 8, "center", `rgba(${this.acc},0.35)`);
      return;
    }
    const rows: [string, number | null][] = [["STT", l.stt_ms], ["LLM", l.llm_first_token_ms], ["TTS", l.tts_first_audio_ms], ["TOTAL", l.total_ms]];
    const rowH = Math.min(14, (h - top - 2) / rows.length);
    const x0 = 44;
    const x1 = w - 58;
    const scale = Math.max(1500, l.total_ms ?? 0);
    rows.forEach(([name, v], i) => {
      const y = top + i * rowH + rowH / 2;
      this.text(ctx, name, 0, y, 8);
      ctx.fillStyle = `rgba(${this.acc},0.1)`;
      ctx.fillRect(x0, y - 2, x1 - x0, 4);
      if (v != null) {
        ctx.fillStyle = name === "TOTAL" ? `rgba(${this.acc},0.95)` : `rgba(${this.acc},0.6)`;
        ctx.fillRect(x0, y - 2, (x1 - x0) * Math.min(1, v / scale), 4);
        this.text(ctx, `${v} ms`, w, y, 8, "right", `rgba(${this.acc},0.9)`);
      } else this.text(ctx, "—", w, y, 8, "right", `rgba(${this.acc},0.4)`);
    });
  }
}
