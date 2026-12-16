# periflow architecture

Goal: one MX Master 3 and one MonsGeek M1W usable across two or three
computers (Linux, macOS, Windows; Linux and macOS are the primary targets).
The mouse switches natively via HID++ changeHost exactly like Logitech Flow;
the keyboard follows via a network relay. Read docs/research.md for why.

Non-goals for the MVP: clipboard sharing, mDNS peer discovery, relaying the
mouse, receiver pairing UI. All are listed under "Roadmap".

## Process model

- `periflowd`: one daemon per host, reads one TOML config, listens on TCP
  `net.listen_port`, keeps one connection per peer, and serves the CLI on a
  loopback control port with the same framing and auth.
- `periflow`: CLI (`status`, `switch <peer>`, `switch home`) that talks to
  the local daemon over the control port.

## Modules and ownership

| Path | Owner | What |
| --- | --- | --- |
| `periflow/config.py`, `periflow/messages.py`, `periflow/cli.py`, `periflow/input/__init__.py` | coordinator | finished in the base; frozen |
| `periflow/hidpp/**`, `tests/test_hidpp*.py` | hidpp worker | HID++ framing, changeHost, transports, discovery |
| `periflow/input/core.py`, `periflow/input/linux.py`, `tests/test_input*.py` (core, linux) | input worker | EdgeTrigger, PointerTracker, evdev/uinput adapters |
| `periflow/input/macos.py`, `periflow/input/windows.py`, `periflow/input/keymaps.py`, `tests/test_keymaps*.py`, `tests/test_input_macos*.py`, `tests/test_input_windows*.py` | desktop-glue worker | CGEventTap/CGEventPost, LL hooks/SendInput, evdev code maps |
| `periflow/net/**`, `tests/test_net*.py` | net worker | authenticated framed connections, keepalive, reconnect |
| `periflow/daemon.py`, `packaging/`, `README.md` | coordinator | lands after the slices |

Rules for every worker:

- Public names and signatures in `periflow/hidpp/__init__.py`,
  `periflow/input/__init__.py`, `periflow/net/__init__.py` are the contract
  the daemon imports. Internals may be restructured; the contract may not. If
  a contract change is truly needed, post to the board instead of editing it.
- Pure logic first, thin OS adapters after. Everything must import cleanly
  and all tests must pass on Linux with no hardware, no root, no evdev/hid
  package installed: platform-specific imports happen inside functions.
- Commands: `uv run pytest -q` (uses the repo's dev group; uv resolves the
  venv) and `python -m compileall periflow tests`.

## Wire protocol (version 2)

Newline-delimited JSON, UTF-8, one message per line, 64 KiB cap
(`periflow/messages.py`). Shared-secret auth is challenge-response: `Hello`
carries a fresh 256-bit nonce, and `hello_ok` carries
`HMAC-SHA256(token, "periflow-auth-v2|" + own_nonce + "|" + peer_nonce)`.
The token never crosses the wire. A peer whose proof fails is dropped
before any other message. Version 1 sent `sha256(token)` in `Hello`, which
anyone who connected could read and replay. v1 and v2 do not interoperate,
so update every host together.

```
A(active)                          B(passive)
   ---- hello {name,w,h,nonce} -->       (on connect, both directions)
   <-- hello_ok {name,proof} ----
   ---- ping ----> / <---- pong ----     (keepalive; stale peer = unhealthy)

switch sequence, A sends devices to B:
   ---- switch {from_edge, x, y, mouse_channel} -->
       B: warp cursor to entry point, arm KeySink, become ACTIVE
   <-- switch_ack --
       A: send HID++ setCurrentHost(mouse_channel - 1) to the mouse
       A: grab M1W (if host.keyboard_attached), start relaying
   ---- kb_start {device_name, caps} -->
   ---- kb_event {t,c,v} --> (stream)
   ...
switch back: B's EdgeTrigger fires, same dance mirrored.
   On receiving `switch`, the receiver also stops any relay it owns:
   release the keyboard grab, send kb_stop, drop the sink.
   On socket loss: release grab and drop sink immediately (failsafe).
```

Entry position: `x, y` are in the sender's screen coordinates; the receiver
maps them onto its own bounds, mirrored across the shared edge.

Key codes on the wire are Linux evdev codes (`KEY_A = 30` etc.). Linux
injects them directly through uinput. macOS maps to `CGKeyCode` and Windows
to `SendInput` virtual-key/scan codes in `periflow/input/keymaps.py`.

Control channel: the CLI talks to the local daemon over a second serve()
listener on an ephemeral loopback port with the same token, speaking
`Admin {action, arg}` / `AdminOk {text}` (actions: `status`, `switch PEER`).
The daemon publishes `{control_port, pid}` to
`$XDG_STATE_HOME/periflow/periflowd.json`, which is how the CLI finds it.

## The switch state machine (daemon)

Per peer, per host: `ACTIVE` (devices are here) or `PASSIVE` (they are with
the peer).

1. The EdgeTrigger fires only while ACTIVE and only for an edge that has a
   configured peer.
2. Refuse to switch unless the peer connection is `healthy` (authed, fresh
   pong). Log and stay put otherwise. This is the dead-channel protection.
3. Send `switch`, wait for `switch_ack` (with timeout). No ack: abort, stay.
4. Send HID++ `setCurrentHost(peer.mouse_channel - 1)` (wire channels are
   1-based, HID++ is zero-based). Silence is success.
5. If this host has `keyboard_attached = true`: grab the M1W, send
   `kb_start` with its caps, then stream `kb_event`s.
6. The receiver warps its cursor, arms its sink, and runs the same EdgeTrigger
   with an entry grace so the landing position cannot immediately switch
   back.
7. Cookies: after each successful switch, write a cookie byte (a per-pair
   constant) on the channel used, so `periflow status` can report which
   channel the mouse actually lives on even after the peer changed.

Stuck-key hygiene: both KeySource and KeySink must emit/inject key-up for
every held key when stopping (see the protocols in `periflow/input/__init__.py`).

## Edge detection details

- The pointer must be pinned at the edge and accumulate `overshoot_px`
  (default 40 px) of further outward motion before the edge fires; a
  pointer that merely rests at an edge does nothing.
- Corners are dead zones (`corner_deadzone` default 16 px) so OS hot corners
  stay reachable.
- `cooldown` (default 0.3 s) between triggers; `entry_grace` (default 0.5 s)
  after every switch.
- Linux position tracking: read the mouse's evdev node **without** grabbing;
  the compositor keeps its own copy, so this works on X11 and on every
  Wayland compositor, which is exactly where the hook-based Flow clones
  give up. `PointerTracker` clamps the integrated position to the desktop
  bounds; both the real cursor and the model end pinned at the same wall,
  so acceleration differences only make the model lag slightly on the way
  there, never miss the edge. **[assumption]** needs hardware validation of
  the feel; if it is too sticky, a future hook can sync the model from the
  compositor (e.g. `hyprctl cursorpos`) when available.
- Desktop geometry: `host.width/height` are the full bounds of the desktop;
  edge means the outermost edge of the whole desktop. **[assumption]**
  single logical screen; per-monitor edges are a roadmap item.

## Platform matrix

| Concern | Linux | macOS | Windows |
| --- | --- | --- | --- |
| pointer positions | evdev read, no grab, PointerTracker | CGEventTap (Accessibility) | WH_MOUSE_LL hook |
| keyboard grab | EVIOCGRAB | CGEventTap returning None | WH_KEYBOARD_LL returning 1 |
| key injection | uinput | CGEventPost | SendInput |
| cursor warp | uinput virtual ABS pointer | CGWarpMouseCursorPosition | SetCursorPos |
| HID++ transport | stdlib hidraw | hidapi (periflow[hid]) | hidapi (periflow[hid]) |

macOS needs Accessibility permission for the taps; document it (Flow and
OpenLogi need the same). Windows needs no special permission for the hooks.

**[assumption]** for all three warp paths: to be confirmed on hardware in
bring-up; each platform module documents a manual verification checklist.

## Roadmap (post-MVP)

Clipboard sync, mDNS discovery, per-monitor edges, mouse relay fallback for
non-Logitech mice, an M1W QMK raw-HID firmware trigger to switch channels
natively, receiver pairing helpers, GNOME/KDE clipboard portals, and a
Windows service wrapper.
