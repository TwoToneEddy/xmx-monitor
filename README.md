# xmx-monitor

Shows how hard your Intel GPU's XMX units are working, as one extra line in the Gaming Mode
performance overlay (level 4):

    GPU XMX   active 3.2G/s

Higher numbers mean more XMX work. `idle` means none, and `paused` appears outside level 4.

Works on Bazzite with an Intel Panther Lake Arc B390 (for example the Acer Predator Atlas 8).

## Install

In Desktop Mode, open a terminal and run:

    git clone <this repo> ~/xmx-monitor
    cd ~/xmx-monitor
    ./xmx-monitor install

It asks for your password once. Then switch to Gaming Mode and set the performance overlay to
level 4.

## Battery use

Only while the overlay is at level 4: measuring stops the GPU from napping between frames, so
light or frame-capped games use more power (measured +1.2 W at half GPU load, +2.8 W at light
load; nothing at full load). Frame times are not affected. At levels 0–3 it does nothing and
costs nothing.

## Check or remove

    ./xmx-monitor status       # is it working?
    ./xmx-monitor uninstall    # removes everything it added
