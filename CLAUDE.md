# xmx-monitor: notes for working on this repo

Adds a **GPU XMX** row to the Bazzite Gaming Mode level 4 overlay showing the XMX work rate.
Scope is fixed by the owner (2026-12-18): this row only, no further features (no XeSS details).
Requirements and progress log: http://192.168.1.111:8140/p/standalone-xmx-monitor-for-bazzite-gaming-mode-requirements
(append a dated entry after each session). Measurements, commands and versions: `docs/validation-notes.md`.

## Row values

| Row | Meaning |
| --- | --- |
| `active 3.2G/s` | XMX instructions counted in the last 0.5 s window. Rate = XMX execution slots per second (the counters' unit; 8 per DPAS per channel group in the validation kernels), all data types summed, averaged over ~2 s, timed with OA report timestamps. Not a percentage: no utilisation denominator exists. |
| `idle` | a valid window counted zero, or the GPU was in RC6 for ≥98 % of it |
| `paused` | overlay not at level 4 (collector not sampling) |
| `n/a` | no valid unexpired sample: no access, collector stopped or hung, counter reset, read failure |

Scope is the whole GPU (any process, any API). It does not say which game or feature caused the work.
On Mesa 26.3+ (Xe2+), `brw_nir_opt_systolic_vectorize` turns chains of DP4a into DPAS, so XeSS's DP4a
fallback also shows XMX work, just less (Witcher 3: ~0.5G/s DP4a vs ~3.2G/s XeSS XMX). The counters
cannot tell the two XeSS paths apart (both INT8 only).

## How it works

- **Measurement**: xe OA, metric set *VectorEngineProfile* (id 7, GUID `765ea760-…`), counters
  PEC11–15 = `XVE_INST_EXECUTED_XMX_{BF16,FP16,INT2,INT4,INT8}`, format PEC64u64, 576-byte reports
  (timestamp u64 at byte 8, 19.2 MHz; PEC n at 32+8n), period exponent 20 (~109 ms per report).
  The script registers the set itself (208 registers embedded) if missing; EADDRINUSE means it exists.
- **Collector** (`xmx-monitor collect`): system service running as the user with only
  `CAP_PERFMON` (needed because `dev.xe.observation_paranoid=1`). Samples only while mangoapp's
  config says `preset=4` (rescans /proc at most every 5 s). An open OA stream blocks RC6 (+1.4 W
  at idle), so the stream opens only while the GPU is awake and closes after 3 s of idle engines
  (xe PMU engine-active ticks for rcs/bcs/ccs). A GPU in RC6 is reported idle without a stream.
- **Freshness**: each sample expires 2 s after it is taken (CLOCK_BOOTTIME, so suspend counts).
  `row.sh` checks expiry itself with shell builtins, so a dead or hung collector shows `n/a`.
- **Overlay**: Steam writes `preset=N` into mangoapp's `MANGOHUD_CONFIGFILE`. MangoHud's built-in
  preset 4 uses the legacy layout, which cannot show custom rows, so install adds a `[preset 4]` to
  `~/.config/MangoHud/presets.conf` that replicates MangoHud 0.8.4's built-in level 4 in ordered
  layout plus `custom_text=GPU XMX` and `exec=. ~/.local/share/xmx-monitor/row.sh`. Do not add
  `duration=0` or `present_mode=0`: in ordered layout those draw anyway. `status` warns when
  MangoHud's version differs from the replica's.
- **Power cost (measured 2026-12-18, RAPL package power, 30 fps paced OpenCL load, 2×20 s each):**
  ~49% GPU busy per frame: 15.5 W → 16.7 W (+1.2 W, GPU RC6 8.5% → 0%); ~13% busy: 7.5 W → 10.2 W
  (+2.8 W, RC6 52% → 0%); full load: no measurable difference. Work per frame unchanged (no
  frame-time effect). Paused (levels 0–3 / Desktop Mode): idle power with the collector running vs
  stopped 2.03–2.10 W vs 2.03–2.12 W, i.e. no difference. Owner accepted this cost (only at level 4).
  If it ever matters: sample in bursts (e.g. stream open 0.5 s every 2 s, expiry ~3 s).
- Testing only: `XMX_MONITOR_MODE=always xmx-monitor collect -v` collects outside level 4.

## What install changes (all removed by uninstall)

| Path | What |
| --- | --- |
| `~/.local/share/xmx-monitor/` | the script, `row.sh`, `manifest.json`, backup of a pre-existing presets.conf |
| `/etc/systemd/system/xmx-monitor.service` | collector unit (root-owned, runs as the user with `CAP_PERFMON` only) |
| `~/.config/MangoHud/presets.conf` | a marked `# >>> xmx-monitor … # <<< xmx-monitor` block |
| `/run/xmx-monitor/` | runtime state (`state.json`, `row`; tmpfs) |

Manual rollback if the script is gone:

    sudo systemctl disable --now xmx-monitor.service
    sudo rm /etc/systemd/system/xmx-monitor.service && sudo systemctl daemon-reload
    # delete the lines between "# >>> xmx-monitor" and "# <<< xmx-monitor" in ~/.config/MangoHud/presets.conf
    #   (and the "[preset 4]" line above them if nothing else is in that section)
    rm -rf ~/.local/share/xmx-monitor

## Repository

| Path | What |
| --- | --- |
| `xmx-monitor` | the entry script (install / status / uninstall / collect / row) |
| `probe/xmx-probe.py` | read-only discovery probe |
| `tools/xmx-workload.py` | OpenCL workloads: verified DPAS (int8/fp16/bf16), DP4a, and a non-XMX control (alu) |
| `docs/validation-notes.md` | commands, results and versions measured on the handheld |

After changing the script, run `./xmx-monitor install` to update the installed copy and restart
the service. Tested stack: Acer Predator PA08 (Arc B390 `8086:b082`, `xe`), Bazzite 45.20261125,
kernel 7.3.5, Mesa 26.3.1, MangoHud 0.8.4. Other GPUs are refused by `install`.
