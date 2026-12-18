#!/usr/bin/env python3
"""Read-only foreground probe for XMX activity monitoring (milestone 1).

Stdlib only. Changes nothing on the system. Prints what this user can see
and read on the Intel GPU, and classifies each collection path as
ok / denied / unsupported / unavailable / busy.

Usage: probe/xmx-probe.py [--sample SECONDS] [--oa-only] [--timeline]

Run as root (or with dev.xe.observation_paranoid=0) to open the OA stream.
"""
import ctypes
import ctypes.util
import errno
import glob
import json
import os
import struct
import subprocess
import sys
import time

INTEL_VENDOR = "0x8086"

# xe engine classes (include/uapi/drm/xe_drm.h)
ENGINE_CLASS = {"rcs": 0, "bcs": 1, "vcs": 2, "vecs": 3, "ccs": 4}


def read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError as e:
        return default if default is not None else f"<{errno.errorcode.get(e.errno, e.errno)}>"


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None


def classify_errno(e):
    return {
        errno.EACCES: "denied",
        errno.EPERM: "denied",
        errno.ENOENT: "unsupported",
        errno.ENODEV: "unsupported",
        errno.EOPNOTSUPP: "unsupported",
        errno.EINVAL: "unsupported",
        errno.EBUSY: "busy",
    }.get(e, "unavailable")


# ---------------------------------------------------------------- discovery

def find_intel_gpus():
    gpus = []
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]*")):
        if "-" in os.path.basename(card):
            continue  # connector
        dev = os.path.join(card, "device")
        if read(f"{dev}/vendor", "") != INTEL_VENDOR:
            continue
        pci = os.path.basename(os.path.realpath(dev))
        render = [os.path.basename(p) for p in glob.glob(f"{dev}/drm/renderD*")]
        gts = {}
        for gt in sorted(glob.glob(f"{dev}/tile*/gt*")):
            gts[os.path.relpath(gt, dev)] = sorted(os.listdir(f"{gt}/engines"))
        gpus.append({
            "card": os.path.basename(card),
            "pci": pci,
            "pci_id": f"{read(f'{dev}/vendor')[2:]}:{read(f'{dev}/device')[2:]}",
            "driver": os.path.basename(os.path.realpath(f"{dev}/driver")),
            "render": render[0] if render else None,
            "boot_vga": read(f"{dev}/boot_vga", "?"),
            "gts": gts,
            "oa_metric_sets": len(glob.glob(f"{card}/metrics/*")),
        })
    return gpus


def stack_versions():
    osr = {}
    for line in read("/etc/os-release", "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            osr[k] = v.strip('"')
    pkgs = run(["rpm", "-q", "--qf", "%{NAME} %{VERSION}-%{RELEASE}\n",
                "mesa-vulkan-drivers", "terra-gamescope", "terra-mangohud"]) or ""
    return {
        "model": f"{read('/sys/class/dmi/id/sys_vendor')} {read('/sys/class/dmi/id/product_name')}",
        "kernel": os.uname().release,
        "os": osr.get("IMAGE_ID") or osr.get("PRETTY_NAME"),
        "packages": sorted({l for l in pkgs.splitlines() if "not installed" not in l}),
    }


def privileges():
    caps = read("/proc/self/status", "")
    capeff = next((l.split()[1] for l in caps.splitlines() if l.startswith("CapEff")), "0")
    CAP_PERFMON = 38
    return {
        "uid": os.getuid(),
        "cap_perfmon": bool(int(capeff, 16) >> CAP_PERFMON & 1),
        "xe_observation_paranoid": read("/proc/sys/dev/xe/observation_paranoid"),
        "perf_event_paranoid": read("/proc/sys/kernel/perf_event_paranoid"),
    }


# ---------------------------------------------------------------- xe PMU

libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
SYS_perf_event_open = 298  # x86_64


def perf_open(pmu_type, config):
    attr = bytearray(128)
    struct.pack_into("IIQ", attr, 0, pmu_type, 128, config)  # type, size, config
    buf = (ctypes.c_char * 128).from_buffer(attr)
    fd = libc.syscall(SYS_perf_event_open, buf, -1, 0, -1, 0)  # pid=-1 cpu=0: system-wide
    if fd < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return fd


def perf_read(fd):
    return struct.unpack("Q", os.read(fd, 8))[0]


def xe_pmu(gpu, sample_s):
    pmu = f"/sys/bus/event_source/devices/xe_{gpu['pci'].replace(':', '_')}"
    if not os.path.isdir(pmu):
        return {"status": "unsupported", "reason": f"no PMU at {pmu}"}
    ptype = int(read(f"{pmu}/type"))
    events = {os.path.basename(e): read(e) for e in glob.glob(f"{pmu}/events/*")}
    out = {"pmu": os.path.basename(pmu), "events": sorted(events), "engines": {}}
    active = int(events.get("engine-active-ticks", "event=0x2").split("=")[1], 16)
    total = int(events.get("engine-total-ticks", "event=0x3").split("=")[1], 16)
    for gt_path, engines in gpu["gts"].items():
        gt = int(gt_path.rsplit("gt", 1)[1])
        for eng in engines:
            cls = ENGINE_CLASS.get(eng)
            if cls is None:
                continue
            base = (gt << 60) | (cls << 20) | (0 << 12)
            key = f"gt{gt}/{eng}0"
            try:
                fa = perf_open(ptype, base | active)
                ft = perf_open(ptype, base | total)
            except OSError as e:
                out["engines"][key] = {"status": classify_errno(e.errno), "errno": errno.errorcode.get(e.errno)}
                continue
            a0, t0 = perf_read(fa), perf_read(ft)
            time.sleep(sample_s)
            a1, t1 = perf_read(fa), perf_read(ft)
            os.close(fa); os.close(ft)
            dt = t1 - t0
            out["engines"][key] = {
                "status": "ok",
                "busy_pct": round(100.0 * (a1 - a0) / dt, 1) if dt else None,
                "window_s": sample_s,
            }
    statuses = {v["status"] for v in out["engines"].values()}
    out["status"] = "ok" if statuses == {"ok"} else ",".join(sorted(statuses)) or "unavailable"
    out["note"] = "engine busy time only: NOT evidence of XMX execution"
    return out


# ---------------------------------------------------------------- xe OA
#
# Source of the XMX counters. Layout and constants from Mesa
# (src/intel/perf/oa-ptl.xml, src/intel/perf/xe/intel_perf.c,
# src/intel/perf/intel_perf.c) and include/uapi/drm/xe_drm.h.

# PTL (Panther Lake) VectorEngineProfile: raw XMX instruction counters.
# PEC n is a cumulative u64 at byte offset 32 + 8*n of each 576-byte report.
XMX_SET_GUID = "765ea760-ca86-475a-a807-7c75f44b39c9"
XMX_SET_NAME = "VectorEngineProfile"
XMX_PEC = {"bf16": 11, "fp16": 12, "int2": 13, "int4": 14, "int8": 15}
REPORT_SIZE = 576
PEC_BASE = 32

DRM_IOCTL_XE_OBSERVATION = (1 << 30) | (32 << 16) | (ord("d") << 8) | (0x40 + 0x0B)
OA_FMT_PEC64U64 = 5 | (1 << 8) | (1 << 16)   # type PEC, counter_sel 1, size 1, bc 0
PROP = {"sample_oa": 2, "metric_set": 3, "format": 4, "period_exp": 5}
PERIOD_EXPONENT = int(os.environ.get("XMX_PERIOD_EXP", "20"))  # 2^(n+1) ticks of the 19.2 MHz OA timestamp: 20 -> ~109 ms


def oa_metric_id(card, guid):
    return read(f"/sys/class/drm/{card}/metrics/{guid}/id", "") or None


def oa_open(render_node, metric_id):
    props = [(PROP["sample_oa"], 1), (PROP["metric_set"], metric_id),
             (PROP["format"], OA_FMT_PEC64U64), (PROP["period_exp"], PERIOD_EXPONENT)]
    n = len(props)
    arr = (ctypes.c_char * (48 * n))()
    base = ctypes.addressof(arr)
    for i, (prop, val) in enumerate(props):
        nxt = base + 48 * (i + 1) if i + 1 < n else 0
        struct.pack_into("QIIIIQQQ", arr, 48 * i, nxt, 0, 0, prop, 0, val, 0, 0)
    param = (ctypes.c_char * 32)()
    struct.pack_into("QQQQ", param, 0, 0, 0, 0, base)  # type OA=0, op STREAM_OPEN=0
    dfd = os.open(f"/dev/dri/{render_node}", os.O_RDWR | os.O_CLOEXEC)
    try:
        sfd = libc.ioctl(dfd, ctypes.c_ulong(DRM_IOCTL_XE_OBSERVATION), param)
        if sfd < 0:
            e = ctypes.get_errno()
            raise OSError(e, os.strerror(e))
        os.set_blocking(sfd, False)
        return sfd
    finally:
        os.close(dfd)


def oa_drain(sfd, reports, errors):
    while True:
        try:
            buf = os.read(sfd, REPORT_SIZE * 256)
        except BlockingIOError:
            return
        except OSError as e:  # EIO: kernel flags lost report / overflow, then continues
            errors.append(errno.errorcode.get(e.errno, str(e.errno)))
            if len(errors) > 20:
                return
            continue
        if not buf:
            return
        for off in range(0, len(buf) - REPORT_SIZE + 1, REPORT_SIZE):
            r = buf[off:off + REPORT_SIZE]
            ts = struct.unpack_from("Q", r, 8)[0]
            pec = {k: struct.unpack_from("Q", r, PEC_BASE + 8 * n)[0] for k, n in XMX_PEC.items()}
            reports.append((time.monotonic(), ts, pec))


def xe_oa(gpu, priv, sample_s):
    para = priv["xe_observation_paranoid"]
    if gpu["driver"] != "xe":
        return {"status": "unsupported", "reason": f"driver {gpu['driver']}, probe handles xe only"}
    if gpu["pci_id"] != "8086:b082":
        return {"status": "unsupported", "reason": "XMX counter layout only verified for PTL 8086:b082"}
    mid = oa_metric_id(gpu["card"], XMX_SET_GUID)
    if mid is None:
        return {"status": "unavailable",
                "reason": f"{XMX_SET_NAME} ({XMX_SET_GUID}) not registered in sysfs metrics"}
    out = {"metric_set": XMX_SET_NAME, "metric_id": int(mid), "scope": "GPU-wide (OAG, all processes)",
           "counters": {k: f"PEC{n} XVE_INST_EXECUTED_XMX_{k.upper()}" for k, n in XMX_PEC.items()},
           "period_exponent": PERIOD_EXPONENT}
    try:
        sfd = oa_open(gpu["render"], int(mid))
    except OSError as e:
        out["status"] = classify_errno(e.errno)
        out["errno"] = errno.errorcode.get(e.errno)
        if out["status"] == "denied":
            out["reason"] = f"dev.xe.observation_paranoid={para}, CAP_PERFMON={priv['cap_perfmon']}"
        elif out["status"] == "busy":
            out["reason"] = "another OA stream is open on this unit (only one allowed)"
        return out
    reports, errors = [], []
    t_end = time.monotonic() + sample_s
    try:
        while time.monotonic() < t_end:
            time.sleep(0.05)
            oa_drain(sfd, reports, errors)
        oa_drain(sfd, reports, errors)
    finally:
        os.close(sfd)
    out["reports"] = len(reports)
    out["read_errors"] = errors
    if len(reports) < 2:
        out["status"] = "unavailable"
        out["reason"] = "fewer than 2 OA reports in the window (no valid sample)"
        return out
    (h0, t0, p0), (h1, t1, p1) = reports[0], reports[-1]
    deltas, wrapped = {}, []
    for k in XMX_PEC:
        d = p1[k] - p0[k]
        if d < 0:
            wrapped.append(k)
        deltas[k] = d
    # per-report increments, to see whether activity is steady or bursty
    steps = [sum(b[2][k] - a[2][k] for k in XMX_PEC) for a, b in zip(reports, reports[1:])]
    out.update({
        "status": "ok" if not wrapped else "unavailable",
        "reason": f"counter went backwards: {wrapped}" if wrapped else None,
        "window_host_s": round(h1 - h0, 3),
        "window_gpu_ticks": t1 - t0,
        "xmx_slots": deltas,
        "xmx_slots_total": sum(deltas.values()),
        "reports_with_activity": sum(1 for x in steps if x > 0),
        "first_raw": p0,
        "timeline": [[round(b[0] - h0, 2), b[1] - a[1], {k: b[2][k] - a[2][k] for k in XMX_PEC if b[2][k] != a[2][k]}]
                     for a, b in zip(reports, reports[1:])] if "--timeline" in sys.argv else None,
        "state": "active" if sum(deltas.values()) > 0 else "idle",
    })
    return out


def main():
    sample_s = 1.0
    if "--sample" in sys.argv:
        sample_s = float(sys.argv[sys.argv.index("--sample") + 1])
    report = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "stack": stack_versions(),
              "privileges": privileges(), "gpus": []}
    for gpu in find_intel_gpus():
        if "--oa-only" not in sys.argv:
            gpu["xe_pmu"] = xe_pmu(gpu, sample_s)
        gpu["xe_oa"] = xe_oa(gpu, report["privileges"], sample_s)
        report["gpus"].append(gpu)
    if not report["gpus"]:
        report["error"] = "no Intel GPU found"
    print(json.dumps(report, indent=2))
    return 0 if report["gpus"] else 1


if __name__ == "__main__":
    sys.exit(main())
