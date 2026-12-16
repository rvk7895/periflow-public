# periflow


Use one mouse and one keyboard across several computers, Flow-style.

- The mouse is a Logitech Easy-Switch device (MX Master 3 and friends) paired
  to every host on its own channel. When the pointer pushes through a screen
  edge, the active host tells the mouse to change channel with one HID++
  command, and the mouse keeps talking directly to the next host's receiver.
  No mouse input travels over the network, so there is no added latency.
- The keyboard (any keyboard; built and tested against a MonsGeek M1W)
  follows the mouse: the host it is plugged into grabs its events and
  relays them to the active host, which injects them locally. The M1W's own
  Fn channel combos (E/R/T for Bluetooth, Y for 2.4 GHz, U for wired)
  remain the manual escape hatch.
- Edge detection reads the mouse's raw events instead of compositor hooks,
  so it works on X11 and on Wayland compositors such as Hyprland, which is
  exactly where the hook-based Flow clones give up.

Runs on Linux (primary), macOS, and Windows. `docs/research.md` explains how
Logitech Flow does this and why periflow's design is what it is;
`docs/architecture.md` is the full design, wire protocol, and state machine.

## Install

Linux:

```sh
git clone https://github.com/rvk7895/periflow-public.git periflow && cd periflow
uv tool install --editable ".[linux]"   # or: pip install 'periflow[linux]'
sudo cp packaging/50-periflow.rules /etc/udev/rules.d/   # hidraw + uinput access
sudo udevadm control --reload && sudo udevadm trigger
```

macOS (the same command without `--extra linux`, then):

```sh
uv tool install --editable ".[hid]" --with pyobjc-framework-Quartz --with pyobjc-framework-Cocoa
```

Windows needs nothing beyond the package itself. The macOS and Windows input
backends are built and unit-tested here but need a first run on real
hardware; `docs/platform-notes.md` has the checklist.

## Hardware setup

1. Pair the mouse with every host on its own Easy-Switch channel (1-3),
   either by buying a receiver per host (Solaar can pair: `solaar pair`) or
   by using a Bluetooth channel. Write down which channel belongs to which
   host.
2. Plug the keyboard into the host it lives on (wired or its dongle).
3. Give every host a copy of the config with the same `auth.token`.

## Configure

Copy `config.example.toml` to `~/.config/periflow/periflow.toml` on each
host and edit it: host name and desktop bounds, the mouse's channel on this
host, which edge leads to which peer, and the channel the mouse uses on that
peer. Exactly one host in a pair sets `keyboard_attached = true`.

## Run

```sh
periflowd                    # the daemon (also: periflow daemon)
periflow status              # active state, peer health, mouse presence
periflow switch macbook      # manual switch without touching an edge
```

Autostart, so both hosts find each other on their own after a boot or a
crash (each daemon keeps redialling its peers with backoff):

- Linux: `packaging/periflowd.service`, a systemd user unit
  (`systemctl --user enable --now periflowd`).
- macOS: `packaging/macos/install-launchagent.sh` builds
  `~/Applications/periflow.app`, a small ad-hoc-signed launcher
  (`packaging/macos/launcher.c`), and installs a LaunchAgent that starts it at
  login and restarts it on exit. Grant Accessibility to **periflow.app**
  once, not to python: the launcher spawns python as its child, so the grant
  covers this daemon only. Log: `~/Library/Logs/periflowd.log`.

The daemon refuses to send devices to a peer that is not healthy (recent
pong on an authenticated connection), because a mouse parked on a dead
channel is only recoverable with the button underneath it. If the peer dies
while holding your keyboard, periflow releases the local grab immediately so
the keyboard keeps working.

## Status of the code

A full code review with every known bug and its status is in
`docs/review-2026-12.md`.


320 tests pass with no hardware, no root, and no network beyond loopback:
the HID++ wire format is tested byte-exactly against the published specs,
the edge trigger and relay state machines behaviorally, and the peer
protocol over real loopback sockets. What that cannot cover is real radio
behavior; bring-up checklists for the first run on real hardware live in
`periflow/input/linux.py` (module docstring) and `docs/platform-notes.md`.

Roadmap: clipboard sharing, mDNS discovery instead of addresses, per-monitor
edges, a QMK firmware hook for the M1W so it can switch channels natively
too. See `docs/architecture.md`, "Roadmap".

## License

MIT, see `LICENSE`.
