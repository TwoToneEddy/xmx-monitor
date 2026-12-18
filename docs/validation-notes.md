# Validation notes (target device)

Each entry records the date, the commands and the results. Everything here was measured on
the handheld unless it says otherwise.

## 2026-12-18 — discovery, step 1 (stack)

Host `bazzite`, Desktop Mode (KDE Wayland). Gamescope was not running when this was taken.

| Item | Value | Command |
| --- | --- | --- |
| Model | Acer Predator PA08-I51 (board F900_PTG, V1.03) | `cat /sys/class/dmi/id/{sys_vendor,product_name}` |
| GPU | Intel Panther Lake Arc B390, PCI `8086:b082` rev 04, `0000:00:02.0` | `lspci -nn` |
| Driver | `xe` | `readlink /sys/class/drm/card1/device/driver` |
| Nodes | `card1`, `renderD128` (only GPU; `boot_vga=1`) | `ls -l /dev/dri/by-path` |
| GTs | gt0: rcs, ccs, bcs. gt1 (media): vcs, vecs | `ls .../tile0/gt*/engines` |
| Kernel | 7.3.5-ogc3.1.fc45.x86_64 | `uname -r` |
| Bazzite | bazzite-deck:stable 45.20261125 (2026-11-25) | `rpm-ostree status --booted` |
| Mesa | 26.3.1-2.fc45 (Vulkan: "Intel(R) Arc(tm) B390 (PTL)") | `rpm -q`, `vulkaninfo` |
| Gamescope | terra-gamescope 3.17.0^1 (`3.17.0-ogc1+`) | `gamescope --version` |
| MangoApp | terra-mangohud 0.8.4-2 (`/usr/bin/mangoapp`) | `rpm -qf /usr/bin/mangoapp` |
| Steam | not recorded yet (record in Gaming Mode) | |

Single GPU, so the game necessarily uses `0000:00:02.0`.

## 2026-12-18 — discovery, step 2 (metrics exposed)

**xe PMU** (`/sys/bus/event_source/devices/xe_0000_00_02.0`, perf type 16). Events:
`engine-active-ticks`, `engine-total-ticks`, `gt-c6-residency`, `gt-actual-frequency`,
`gt-requested-frequency`. These give per-engine busy time and clocks only, which the
requirements rule out as XMX evidence. Kept as context and as a liveness check.

**xe OA (observation) streams**: 14 metric sets in `/sys/class/drm/card1/metrics/<guid>/id`.
All 14 GUIDs appear in `/usr/lib64/libvulkan_intel.so`, so Mesa carries their definitions.
Mesa's OA tables include XMX-specific counters (which platform/set each belongs to is not yet established):

- `XVE_INST_EXECUTED_XMX_ALL`: "Number of execution slots taken by instructions executed in XMX pipe" (events)
- `XVE_INST_EXECUTED_XMX_ALL_UTILIZATION`: percentage of execution slots (percent)
- `XmxActive` / "XMX Pipe Active": "percentage of time in which XVE XMX pipeline was actively processing"
- per-type: `..._XMX_FP16`, `_BF16`, `_INT8`, `_INT4`, `_INT2`; `XVE_PIPE_ALU0_AND_XMX_ACTIVE`

Command: `strings -n4 /usr/lib64/libvulkan_intel.so | grep -i xmx`

These are the candidate **GPU XMX** source: they are GPU-wide and sampled outside the game.
Still to do: map each GUID to its metric-set name for PTL, and confirm
which set carries an XMX counter on this platform.

## 2026-12-18 — discovery, step 3 (access as user `lee`, uid 1000)

`probe/xmx-probe.py`, run from Desktop Mode as the same user Gaming Mode uses:

| Path | Result | Cause |
| --- | --- | --- |
| xe PMU engine-active-ticks (all 5 engines) | **denied** (EACCES) | `kernel.perf_event_paranoid=2`, no CAP_PERFMON |
| xe OA system-wide stream (VectorEngineProfile, id 7) | **denied** (EACCES from `DRM_IOCTL_XE_OBSERVATION`) | `dev.xe.observation_paranoid=1`, no CAP_PERFMON |
| Vulkan `VK_KHR_performance_query` | not exposed | same gate |

So any real measurement needs a privilege. Options to evaluate and document before
proposing a persistent change:

1. `sysctl dev.xe.observation_paranoid=0`: opens OA to all local users system-wide. It is the broadest option.
2. A small collector binary with `cap_perfmon` file capability. That is narrower, but on
   Bazzite it would need a writable path that keeps xattrs (e.g. `/usr/local`, `/var`).
3. A systemd system service that runs the collector as root and writes a user-readable
   status file. That needs a root unit but avoids routine root execution by the user.

### Same probe as root (2026-12-18 09:45, Desktop Mode, idle)

`sudo probe/xmx-probe.py`: every xe PMU engine counter opened (status ok). Busy over 1 s:
rcs0 0.1 %, ccs0/bcs0/vcs0/vecs0 0.0 %. The user-level EACCES is therefore purely the
`perf_event_paranoid` / CAP_PERFMON gate, not missing support. The OA stream was not opened yet
(the probe doesn't implement it).

## 2026-12-18 — XMX counters on PTL

Source: Mesa main `b5fa528` (2026-12-18), `src/intel/perf/oa-ptl.xml`. Mapping of the 14 live
sysfs metric sets to names (by `hw_config_guid`): RenderBasic=12, ComputeBasic=14,
DepthProfile=8, DeviceCacheProfile=10, MemoryProfile=5, RenderPipeProfile=2, RTProfile=11,
**VectorEngineProfile=7**, VectorEngineStalls=6, XvePipelineRasterizationProfile=9,
XvePipelineRaytracingProfile=3, TestOa=13, MediaSet2=4, MediaSet1=1.

Only **VectorEngineProfile** (`765ea760-ca86-475a-a807-7c75f44b39c9`) has XMX counters on PTL.
All of them are raw cumulative event counts (units: events, i.e. execution slots):

| Counter | PEC | Description (Mesa) |
| --- | --- | --- |
| XVE_INST_EXECUTED_XMX_BF16 | 11 | execution slots taken by BF16 XMX instructions |
| XVE_INST_EXECUTED_XMX_FP16 | 12 | … FP16 XMX instructions |
| XVE_INST_EXECUTED_XMX_INT2 | 13 | … INT2 XMX instructions |
| XVE_INST_EXECUTED_XMX_INT4 | 14 | … INT4 XMX instructions |
| XVE_INST_EXECUTED_XMX_INT8 | 15 | … INT8 XMX instructions |

PTL has no `XVE_INST_EXECUTED_XMX_ALL` or `XmxActive` (those are in other platforms' files). So
**GPU XMX** = sum of the five. That sum has a coverage gap: XMX ops of any other type (e.g. TF32,
if the hardware has them) would not be counted. There is no utilization denominator in this set,
so the row should show an activity state, not a percentage.

Stream parameters (copied from Mesa's xe backend): OAG unit, `SAMPLE_OA=1`, `OA_METRIC_SET=7`,
`OA_FORMAT=0x10105` (PEC64u64), periodic `OA_PERIOD_EXPONENT=20`. Report = 576 bytes; timestamp
u64 at byte 8, PEC n u64 at byte 32+8n. Scope is GPU-wide, covering all processes.

Caveats to check:
- The metric sets in sysfs are registered by userspace (`OBSERVATION_OP_ADD_CONFIG`), so they
  may not exist after a reboot. A collector may need to register the config itself from the XML register lists.
- Only one OA stream can be open per unit, so the collector competes with other OA users
  (Mesa perf queries, gputop): status needs to report "busy".
- Whether an open OA stream keeps the GPU out of RC6 (battery cost) must be measured.

## 2026-12-18: OA stream as root, idle

`sudo probe/xmx-probe.py --sample 3`: stream opens with `OA_FORMAT=0x10105`, metric id 7.
27 reports in 2.81 s; `window_gpu_ticks` 54.5 M over 2.84 s, which gives a **19.2 MHz** OA
timestamp, so period exponent 20 is 2^21 ticks = **109 ms** per periodic report. Extra reports
also arrive on context switches (12–36 per 0.5 s in practice). All five XMX counters read 0
(raw value too).

## 2026-12-18: counter validation (acceptance test 1)

Workload: `tools/xmx-workload.py` (OpenCL, Intel compute-runtime 26.40.40196.15, extension
`cl_intel_subgroup_matrix_multiply_accumulate`). **Instruction path verified** from IGC ISA dumps
(`IGC_ShaderDumpEnable=1 IGC_DumpToCustomDir=…`, grep `dpas`):

| Kernel | ISA | Counter that moved | Slots counted | Matrix ops issued | Ratio |
| --- | --- | --- | --- | --- | --- |
| int8 | `dpas.8x8 … r4:b r22.0:b` | INT8 only | 13,762,560,000 | 1,720,320,000 | **8.000** |
| fp16 | `dpas.8x8 … r19:hf r15.0:hf` | FP16 only | 41,943,040,000 | 5,242,880,000 | **8.000** |
| bf16 | `dpas.8x8 … r19:bf r15.0:bf` | BF16 only | 41,779,200,000 | 5,222,400,000 | **8.000** |
| alu (control) | no dpas | none | 0 | n/a | n/a |

Each `dpas.8x8` takes exactly 8 execution slots. The counters are exact, type-specific, and
zero for a non-XMX kernel. The control kept `ccs0` at **100 % busy** (xe PMU) while XMX stayed
0, which shows that engine busy time is not evidence of XMX.

Timeline (`--timeline`, fp16, 2 s run inside a 4 s window): 0 for 9 reports, a partial report,
then 2.19–2.38 G slots per 105 ms report for the whole run, a partial report, then 0 again.
On/off transitions are visible within one report (~0.1 s).

## 2026-12-18: power cost of the OA stream

| Condition | gt0 RC6 residency | Package power (RAPL, on AC) |
| --- | --- | --- |
| idle, no stream | 4997/5000 ms | 1.42–1.45 W |
| idle, stream open (exp 20) | **0**/5000 ms | 2.85–2.89 W |
| idle, stream open (exp 23, 26) | 0 ms | 2.85–2.99 W |
| busy (alu), no stream | n/a | 23.4–24.7 W |
| busy (alu), stream open | n/a | 23.4–23.5 W |
| after stream closed | 3018/3000 ms | n/a |

An open stream blocks RC6 whatever the sampling rate (the driver holds the GT awake). It costs
about +1.4 W at idle and nothing measurable under load. Design consequence: collect only while
level 4 is shown, open the stream only while the GPU is awake, close it after 3 s of idle engines.

## 2026-12-18: privilege

Collector as uid 1000 with only `CAP_PERFMON` (ambient; `setpriv`, then the systemd unit) opens
the OA stream and the xe PMU. Without it: `unavailable: access denied: needs CAP_PERFMON or
dev.xe.observation_paranoid=0`. Chosen over `observation_paranoid=0` (system-wide, all users) and
over a root daemon.

Metric-set registration: the kernel module does not contain the sets (no GUIDs in `xe.ko`).
Something privileged registered all 14 after boot (not identified; `plugin_loader` as root is a
candidate). The collector registers VectorEngineProfile itself (208 registers from Mesa
`oa-ptl.xml`) if it is missing. Tested: re-adding returns `EADDRINUSE`, after the kernel's register
whitelist check. **Still to test: a fresh boot where nothing registered it.**

## 2026-12-18: collector behaviour (Desktop Mode, `mode=always`)

| Check | Result |
| --- | --- |
| GPU asleep | `idle (rc6)`, RC6 98–99 % per 0.5 s, no stream |
| XMX workload | `active (oa)`; first valid window ~1 s after GPU wakes (open + baseline) |
| stop | `idle` within one 0.5 s window |
| non-XMX load | `idle (oa)` at 100 % engine busy |
| engines idle 3 s | stream closed; RC6 back to 2965/3000 ms |
| collector SIGSTOP during activity | row `active`, then `n/a` at +2 s (expiry); `active` again on SIGCONT |
| collector killed | `n/a` within 2 s; systemd restarts it after 2 s |
| no CAP_PERFMON | `unavailable` with the reason |

CPU use (cgroup `CPUUsageNSec`, 20 s): paused 0.51 %→ lower after 1.5 s paused loop, RC6 path
0.23 %, stream open 0.09 % of one core. Memory peak 11.6 MB.

## 2026-12-18: overlay (step 4, partly)

From the session scripts (`/usr/share/gamescope-session-plus/`): `MANGOHUD_CONFIGFILE=$(mktemp
/tmp/mangohud.XXXXXXXX)`, `STEAM_MANGOAPP_PRESETS_SUPPORTED=1`, mangoapp restarted in a loop.
The session file contained `preset=2` with `control=mangohud`, so Steam writes `preset=N`.
MangoHud 0.8.4 source (`overlay_params.cpp`): presets are read from
`$XDG_CONFIG_HOME/MangoHud/presets.conf` per preset and fall back to built-ins. Built-in preset
4 = `full` plus overrides, using the **legacy layout**, which has a fixed element list and cannot
show `custom_text`/`exec`. Integration therefore writes a `[preset 4]` that reproduces it in the
ordered layout, plus the row. Built-in vs replica compared on vkcube (MangoHud layer, `preset=4`,
`MANGOHUD_PRESETSFILE=/nonexistent` for built-in): same elements and order, and the extra row
`GPU XMX  active` at the bottom. (`duration=0` had to be dropped: that element draws even when
disabled, and so does `present_mode`.) `exec` runs in MangoHud's persistent `/bin/sh` from the
stats thread every `fps_sampling_period` (500 ms); `row.sh` uses builtins only.

**Not yet verified: the real Gaming Mode slider (levels 0–4, live change in a game, session
restart, reboot). A desktop MangoHud test does not establish it.**

## 2026-12-18: lifecycle (Desktop Mode)

status before install: reasons for each failure. install ×2: one unit, one process, one block
("already integrated"). User edit added after install (`[preset 9]`) kept by uninstall;
uninstall ×2: second reports nothing to remove. status while uninstalled works. Reinstall OK.

## Open / next

- [x] Stream opens as root, valid idle samples.
- [x] Counter validation with verified DPAS workloads.
- [ ] Reboot: are the metric sets there? Does self-registration work if not?
- [ ] Gaming Mode: slider levels 0-4, live change in a game, session restart.
- [ ] XeSS comparison in one game/scene (XMX path / fallback / off).
- [ ] Suspend/resume during a game.
- [ ] Game independence: Proton game, native Vulkan game, a game without XeSS, a ClawDeck-managed game.
- [ ] Frame-time with and without the collector in a game.
- [ ] Record the Steam client version in Gaming Mode.

## 2026-12-18 — first Gaming Mode game test: The Witcher 3 (DX12, Proton-GE, ClawDeck-managed)

Owner's observations at level 4: XeSS → **active**; FSR → **idle**; `IGDEXT_FORCE_FALLBACK=1` (XeSS DP4a fallback) → **active** throughout gameplay.

Investigation of the fallback result:

- **The shim did fall back.** Debug launch (ClawDeck one-shot `292030.debug`, 10:49): `igdext_trace.log` shows `fallback: IGDEXT_FORCE_FALLBACK` and every XeSS / XeLL extension context `declined (fallback)`. The patched driver logged no CM kernel injection (`ANV_CM_DEBUG=1`, zero `ANV CM` lines). No Intel XMX kernels ran.
- **The collector still saw real XMX execution:** 10:49:38–10:50:20 active (e.g. 147,824,640 XMX slots in 187 reports, engines 61% busy), consistent with the earlier fallback launch (~1.4–1.5e8 slots per window, about a tenth of the XMX-path launch at 0.8–1.6e9).
- **DP4a itself does not count as XMX.** New `tools/xmx-workload.py dp4a` (OpenCL `dot_acc_sat_4x8packed_ss_int`; IGC dump shows `dp4a`, no `dpas`): 316 reports, all XMX counters 0 (alu 0; int8 2.26e10 in the same series).
- **Cause: Mesa converts XeSS's DP4a shaders to DPAS.** Mesa 26.3.1 `src/intel/compiler/brw/brw_nir_opt_systolic_vectorize.c` (run from `brw_nir.c` for every shader, Xe2+ i.e. `devinfo->ver >= 20`, SIMD16) finds chains of `sdot_4x8_iadd` whose one operand is loaded from a convergent, linearly increasing address (network weights) and rewrites them as `dpas`. vkd3d-proton turns XeSS's HLSL `dot4add_i8packed` into exactly those ops. No environment switch disables the pass.

Conclusion: on Xe2/Xe3 with Mesa ≥ 26.3, XeSS's "DP4a" fallback partly executes on XMX, so **active** is a correct hardware reading, not a false positive. This is the GPU-wide scope the row is labelled with. Consequences:
- "XMX vs DP4a" cannot be used as an active/idle control on this stack; upscaling off or FSR is the idle control. The XeSS comparison test records XeSS-XMX ≈ 1e9 slots/s-scale vs XeSS-DP4a ≈ 1e8 (different magnitude, same state).
- A future "XeSS path" row (phase 2) must come from the shim's trace, not from the counters.

### Per-type split, XeSS XMX vs DP4a (Witcher 3, same spot, level 4)

Collector's 10 s per-type summaries (journal):

| Launch | Path | XMX slots per 10 s | Types |
| --- | --- | --- | --- |
| 10:57:22, `IGDEXT_FORCE_FALLBACK=1` | DP4a (Mesa DP4a→DPAS) | 5.11e9 – 5.38e9 | INT8 only |
| 10:58:37, `IGDEXT_FORCE_FALLBACK=0` | XeSS XMX kernels | 3.16e10 | INT8 only |

No FP16/BF16 on either path (the two f32-accumulator `dpas2` kernels in the game's set did not register; likely not per frame). The data type cannot tell the paths apart; only the magnitude differs (~6x here), and that depends on resolution, frame rate and game, so it is not used. Which XeSS path a game runs must come from the shim (phase 2).

## 2026-12-18 — overhead: power with the OA stream open (frame-capped load)

Paced OpenCL ALU load at 30 fps (scratch script modelled on `tools/xmx-workload.py`), 20 s per run, RAPL package energy
(`/sys/class/powercap/intel-rapl:0/energy_uj`), GPU RC6 from `gtidle/idle_residency_ms`. "ON" = a foreground
collector with `XMX_MONITOR_MODE=always` (stream open throughout), "OFF" = no stream.

| GPU busy per frame | OFF | ON | RC6 OFF → ON |
| --- | --- | --- | --- |
| 16.2 ms (49%) | 15.65 / 15.38 W | 16.86 / 16.56 W | 8.5% → 0% |
| 4.4 ms (13%) | 7.46 / 7.48 W | 10.40 / 10.09 W | 52% → 0–1.4% |

GPU work per frame is the same in both, so no frame-time effect; the cost is power (RC6 blocked between frames),
which on a TDP-limited handheld could lower clocks slightly in power-limited light games. Full load: no difference
(earlier measurement).

Paused collector (no mangoapp / not level 4), idle, 30 s each: running 2.03 / 2.10 W, stopped 2.12 / 2.03 W: no
difference. The service has no `XMX_MONITOR_MODE`; the journal shows `stream closed: overlay not at level 4` each time
the slider left level 4. So the cost exists only while level 4 is shown. Owner accepted it; burst sampling noted in
CLAUDE.md as the fix if it ever matters.

Owner confirmed the row with the work rate works in game (Gaming Mode, level 4).
