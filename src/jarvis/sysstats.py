"""System telemetry for the HUD's instrument tiles (hud/src/widgets.ts): one `SystemStats` event every `interval_s`.

Everything is read in-process and cheaply — no subprocess per sample, nothing that needs admin rights:

  CPU load (total + per core), memory,     psutil
  network rate, drives, battery, uptime
  GPU load / temperature / power / VRAM    NVML — nvml.dll ships with the NVIDIA driver; called through ctypes.
                                           No NVIDIA GPU → the GPU fields stay None and the tiles show "—".
  CPU temperature                          Windows' "Thermal Zone Information" performance counter (the ACPI thermal
                                           zones, hottest one). Not every machine exposes one → None.

Each source is optional: whatever fails to initialise is simply left out, and a failing read never breaks the others.
`python -m jarvis.sysstats` prints one sample (handy for checking what a machine can report).
"""

from __future__ import annotations

import contextlib
import ctypes
import sys
import time

import psutil
from loguru import logger

from jarvis.events import DiskStat, SystemStats

DISKS_EVERY_S = 30.0  # drive usage changes slowly, and asking can wake a sleeping disk
MAX_DISKS = 4


class _Nvml:
    """First NVIDIA GPU through the driver's management library (the same numbers nvidia-smi prints)."""

    class _Util(ctypes.Structure):
        _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

    class _Mem(ctypes.Structure):
        _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]

    def __init__(self) -> None:
        self.lib = ctypes.CDLL("nvml.dll" if sys.platform == "win32" else "libnvidia-ml.so.1")
        if self.lib.nvmlInit_v2() != 0:
            raise OSError("nvmlInit failed")
        self.h = ctypes.c_void_p()
        if self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self.h)) != 0:
            raise OSError("no NVML device 0")
        buf = ctypes.create_string_buffer(96)
        name = buf.value.decode(errors="replace") if self.lib.nvmlDeviceGetName(self.h, buf, 96) == 0 else "GPU"
        self.name = name.replace("NVIDIA ", "").replace("GeForce ", "").strip() or "GPU"

    def read(self) -> dict[str, float | None]:
        out: dict[str, float | None] = {"pct": None, "temp": None, "power": None, "used": None, "total": None}
        util = self._Util()
        if self.lib.nvmlDeviceGetUtilizationRates(self.h, ctypes.byref(util)) == 0:
            out["pct"] = float(util.gpu)
        t = ctypes.c_uint()
        if self.lib.nvmlDeviceGetTemperature(self.h, 0, ctypes.byref(t)) == 0:  # 0 = the GPU core sensor
            out["temp"] = float(t.value)
        mw = ctypes.c_uint()
        if self.lib.nvmlDeviceGetPowerUsage(self.h, ctypes.byref(mw)) == 0:
            out["power"] = round(mw.value / 1000, 1)
        mem = self._Mem()
        if self.lib.nvmlDeviceGetMemoryInfo(self.h, ctypes.byref(mem)) == 0:
            out["used"], out["total"] = round(mem.used / 1e9, 2), round(mem.total / 1e9, 2)
        return out


class _ThermalZones:
    """Hottest ACPI thermal zone in °C — on laptops that is the CPU (or right next to it). Windows only."""

    def __init__(self) -> None:
        import win32pdh

        self.pdh = win32pdh
        self.query = win32pdh.OpenQuery()
        self.counter = win32pdh.AddEnglishCounter(self.query, r"\Thermal Zone Information(*)\Temperature")
        if self.read() is None:
            raise OSError("no thermal zone reports a temperature")

    def read(self) -> float | None:
        self.pdh.CollectQueryData(self.query)
        zones = self.pdh.GetFormattedCounterArray(self.counter, self.pdh.PDH_FMT_DOUBLE)
        temps = [k - 273.15 for k in zones.values() if 283.0 < k < 400.0]  # kelvin; some zones are stuck at 0 or nonsense
        return round(max(temps), 1) if temps else None


class Collector:
    """`collect()` returns one sample; rates (CPU %, network) are measured since the previous call."""

    interval_s = 2.0

    def __init__(self) -> None:
        self.gpu: _Nvml | None = None
        self.zones: _ThermalZones | None = None
        with contextlib.suppress(Exception):  # no NVIDIA driver: no GPU block
            self.gpu = _Nvml()
        if sys.platform == "win32":
            with contextlib.suppress(Exception):  # no thermal zone counter on this machine
                self.zones = _ThermalZones()
        logger.debug("telemetry sources: gpu={} cpu-temperature={}", self.gpu.name if self.gpu else "none", "thermal zone" if self.zones else "none")
        self._disks: list[DiskStat] = []
        self._disks_at = 0.0
        self.reset()

    def reset(self) -> None:
        """Start the rate measurements over (call while nobody is watching, so the next sample covers one interval)."""
        psutil.cpu_percent(interval=None, percpu=True)
        self._net = psutil.net_io_counters()
        self._t = time.perf_counter()

    def _drives(self) -> list[DiskStat]:
        now = time.monotonic()
        if self._disks and now - self._disks_at < DISKS_EVERY_S:
            return self._disks
        out: list[DiskStat] = []
        for part in psutil.disk_partitions(all=False):
            if "cdrom" in part.opts or "removable" in part.opts or not part.fstype:
                continue
            try:
                u = psutil.disk_usage(part.mountpoint)
            except OSError:
                continue
            name = part.device.rstrip("\\/") if sys.platform == "win32" else part.mountpoint
            out.append(DiskStat(name=name[:12], used_pct=round(u.percent, 1), free_gb=round(u.free / 1e9, 1), total_gb=round(u.total / 1e9, 1)))
            if len(out) >= MAX_DISKS:
                break
        self._disks, self._disks_at = out, now
        return out

    def collect(self) -> SystemStats:
        cores = psutil.cpu_percent(interval=None, percpu=True)
        net = psutil.net_io_counters()
        now = time.perf_counter()
        dt = max(now - self._t, 1e-3)
        up = (net.bytes_sent - self._net.bytes_sent) * 8 / 1000 / dt
        down = (net.bytes_recv - self._net.bytes_recv) * 8 / 1000 / dt
        self._net, self._t = net, now
        mem = psutil.virtual_memory()
        gpu: dict[str, float | None] = {}
        if self.gpu is not None:
            with contextlib.suppress(Exception):
                gpu = self.gpu.read()
        cpu_temp = None
        if self.zones is not None:
            with contextlib.suppress(Exception):
                cpu_temp = self.zones.read()
        disks: list[DiskStat] = []
        with contextlib.suppress(Exception):
            disks = self._drives()
        bat = psutil.sensors_battery()
        return SystemStats(
            cpu_pct=round(sum(cores) / max(1, len(cores)), 1),
            cpu_cores=[round(c) for c in cores],
            cpu_temp_c=cpu_temp,
            mem_pct=mem.percent,
            mem_used_gb=round(mem.used / 1e9, 1),
            mem_total_gb=round(mem.total / 1e9, 1),
            gpu_name=self.gpu.name if self.gpu else None,
            gpu_pct=gpu.get("pct"),
            gpu_temp_c=gpu.get("temp"),
            gpu_power_w=gpu.get("power"),
            vram_used_gb=gpu.get("used"),
            vram_total_gb=gpu.get("total"),
            net_up_kbps=round(up, 1),
            net_down_kbps=round(down, 1),
            battery_pct=int(bat.percent) if bat else None,
            plugged=bool(bat.power_plugged) if bat else None,
            disks=disks,
            uptime_s=int(time.time() - psutil.boot_time()),
            procs=len(psutil.pids()),
        )


if __name__ == "__main__":
    c = Collector()
    time.sleep(1.0)
    t0 = time.perf_counter()
    sample = c.collect()
    print(f"collected in {(time.perf_counter() - t0) * 1000:.1f} ms")
    for k, v in sample.model_dump().items():
        print(f"  {k:14s} {v}")
