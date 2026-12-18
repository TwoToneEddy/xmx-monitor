# xmx-monitor

Adds one row, **GPU XMX**, to the SteamOS-style level 4 performance overlay in Bazzite
Gaming Mode. It shows whether the Intel XMX units are executing instructions right now:

| Row | Meaning |
| --- | --- |
| `active 31.6G/s` | XMX instructions were counted in the last completed 0.5 s window. The figure is XMX work in execution slots per second (the hardware counters' unit: 8 per DPAS instruction per channel group in the validation kernels), summed over all data types and averaged over about 2 s. It is a rate, not a percentage: the hardware gives no maximum to divide by. Compare it between settings in the same game and scene; on Mesa 26.3+ XeSS's DP4a fallback also produces some XMX work, typically far less (Witcher 3: ~0.5G/s DP4a vs ~3.2G/s XeSS XMX) |
| `idle` | a valid window counted zero XMX instructions, or the GPU was asleep (RC6) for ≥98 % of it |
| `n/a` | no valid, unexpired sample: no access, collector stopped or hung, counter reset, read failure |

Scope is the **whole GPU**: any process, any API, with or without XeSS, from upscaling,
frame generation or anything else. The row does not say which game or feature caused the activity.
Works with or without ClawDeck. No launch options, wrappers or per-game changes.

Tested on: Acer Predator PA08 (Panther Lake Arc B390, `8086:b082`, `xe`), Bazzite
45.20261125, kernel 7.3.5, MangoHud 0.8.4. Other GPUs are refused by `install`.

## Use

    ./xmx-monitor install      # once; asks for sudo to install the collector service
    ./xmx-monitor status       # any time, before or after install
    ./xmx-monitor uninstall    # removes everything it added; safe to repeat

Then in Gaming Mode set the performance overlay to level 4. Levels 0–3 are unchanged.

## How it works

- **Measurement**: the xe driver's OA unit, metric set *VectorEngineProfile*, counters
  `XVE_INST_EXECUTED_XMX_{BF16,FP16,INT2,INT4,INT8}` (execution slots taken by XMX instructions).
  These are hardware event counters. The collector sums them and reads them every 0.5 s
  (one OA report per ~109 ms). No percentage is shown, because the set has no utilisation
  denominator for XMX.
- **Collector** (`xmx-monitor collect`): a system service running as *your user* with one
  capability, `CAP_PERFMON` (needed because `dev.xe.observation_paranoid=1`). It collects only
  while mangoapp's overlay is at level 4. Holding an OA stream open stops the GPU's RC6 sleep
  (+1.4 W at idle), so the stream is opened only while the GPU is awake and closed after 3 s of
  idle engines. A GPU in RC6 is reported idle without opening the stream.
- **Freshness**: each sample expires 2 s after it is taken (CLOCK_BOOTTIME, so suspend
  counts). The row script checks expiry itself, so a dead or hung collector shows `n/a`.
- **Overlay**: Steam selects MangoHud preset N for slider level N. The user file
  `~/.config/MangoHud/presets.conf` gets a `[preset 4]` that reproduces MangoHud 0.8.4's built-in
  level 4, in the ordered layout so it can hold custom rows, plus `custom_text=GPU XMX` and an
  `exec` row. The built-in legacy layout cannot show custom rows. `status` warns when MangoHud's
  version changes.

## What install changes (all removed by uninstall)

| Path | What |
| --- | --- |
| `~/.local/share/xmx-monitor/` | the script, `row.sh`, `manifest.json`, backup of a pre-existing presets.conf |
| `/etc/systemd/system/xmx-monitor.service` | collector service (root-owned unit, runs as you with `CAP_PERFMON` only) |
| `~/.config/MangoHud/presets.conf` | a marked `# >>> xmx-monitor … # <<< xmx-monitor` block |
| `/run/xmx-monitor/` | runtime state (tmpfs, removed when the service stops) |

For testing only, `XMX_MONITOR_MODE=always xmx-monitor collect -v` collects outside level 4
too (costs battery at idle).

## Rollback

`./xmx-monitor uninstall`. If the script is gone:

    sudo systemctl disable --now xmx-monitor.service
    sudo rm /etc/systemd/system/xmx-monitor.service && sudo systemctl daemon-reload
    # delete the lines between "# >>> xmx-monitor" and "# <<< xmx-monitor" in ~/.config/MangoHud/presets.conf
    #   (and the "[preset 4]" line above them if nothing else is in that section)
    rm -rf ~/.local/share/xmx-monitor

## Repository

| Path | What |
| --- | --- |
| `xmx-monitor` | the entry script (install / status / uninstall / collect / row) |
| `probe/xmx-probe.py` | read-only discovery probe (milestone 1) |
| `tools/xmx-workload.py` | OpenCL workloads with verified DPAS (int8/fp16/bf16) and a non-XMX control (alu) |
| `docs/validation-notes.md` | commands, results and versions measured on the handheld |
