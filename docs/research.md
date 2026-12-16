# How Logitech Flow works, and what periflow does instead

This is the grounding document for periflow. Facts are marked **[verified]**
when they come from Logitech's own documentation, protocol documentation, or
published implementations, and **[assumption]** when they still need hardware
confirmation during bring-up.

## What Flow is

Move the pointer against the edge of a screen and your mouse, keyboard and
clipboard continue on the computer that screen belongs to. You can paste text
and drag files between the machines. It works across Windows and macOS, with
two to three computers. **[verified]** (Logitech support article 1500005634742)

## How Flow works underneath

The essential trick: **input never travels over the network.**

- Every Easy-Switch device (MX Master 3 and friends, MX Keys, etc.) is paired
  with every computer on its own channel (1, 2, 3), each pairing through that
  computer's USB receiver or Bluetooth.
- Software on the **currently active** computer watches the pointer. When it
  crosses a configured edge, the software sends the device a command over
  HID++ (Logitech's vendor protocol tunnelled inside the normal HID
  interface) telling it to change channel. The device then simply talks to
  the other computer's receiver. Mouse latency is unchanged because the mouse
  always talks directly to the active host. **[verified]** (openlogi.org
  Flow docs; mxswitch README)
- The network is used only for coordination: discovering peers, agreeing who
  is where, telling the receiving computer which edge and position to place
  the cursor at, and clipboard transfer. **[verified]**
- A Logitech keyboard "follows" the same way: it is also an Easy-Switch
  device, so the same change-channel command moves it. **[verified]**
- On macOS the agent needs Accessibility access for the pointer hook.
  **[verified]**

The command Flow sends is HID++ feature `0x1814` `changeHost`:

- fn 0 `getHostInfo` -> host count, current zero-based channel, flags
- fn 1 `setCurrentHost(host)` -> switch to a zero-based channel
- fn 2/3 -> a persistent "cookie" byte per channel, which the software uses
  to recognize which channel belongs to which computer **[verified]**
  (openlogi.org HID++ reference, cross-checked against Solaar and a static
  analysis of Logi Options+ 2.8)
- A successful `setCurrentHost` **never replies**: the device has already
  dropped off this host by the time it would answer. Silence is success.
  **[verified]** (mxswitch README)

HID++ wire format, needed for every request: **[verified]** (mxswitch README,
openlogi.org)

```
byte 0    report id      0x10 short (7 bytes), 0x11 long (20 bytes)
byte 1    device index   0xFF direct (Bluetooth/USB), 1..6 behind a receiver
byte 2    feature index  position of the feature in THIS device's table
byte 3    (function << 4) | software id
byte 4+   parameters
```

Two traps worth restating:

- The **feature index is not the feature id**. `0x1814` names changeHost,
  but the byte in the report is its position in the device's feature table,
  which is firmware-specific. Resolve it at runtime via the root feature
  `0x0000` (function 0, `GetFeature`), never hardcode it.
- A channel switch can only be sent by the machine the device is currently
  connected to. An idle computer cannot summon the mouse; only the active
  host can send it away. Periflow therefore runs on every host.

Receivers: the MX Master 3 (original) ships with a Unifying receiver; the
vendor HID interface is usage page `0xFF00` (usage 1 short, 2 long). Bolt
receivers (MX Master 3S era) use usage page `0xFF43`. HID++ also works over
Bluetooth with device index `0xFF`. **[verified]** (Solaar source,
openlogi.org)

## Why Flow does not exist on Linux

- Logi Options+ itself has no Linux build. **[verified]**
- The ecosystem has pieces but no complete Flow: **[verified]**
  - **Solaar** manages Unifying/Bolt receivers and can pair devices, but
    has no edge-triggered Flow orchestration (open issue #672).
  - **logiops/PixlOne** remaps buttons; Flow is issue #23, still open.
  - **mxswitch** (github.com/marcocosta97/mxswitch) sends the changeHost
    command from the CLI with no Options+. It proves the Linux path works
    but has no edge detection, no coordination, no keyboard follow.
  - **OpenLogi** (openlogi.org) is a full Flow reimplementation that runs
    on Linux as well as macOS and Windows. It is the closest prior art and
    confirms the design, but: its keyboard follow also requires the keyboard
    to be an Easy-Switch device, and on Linux a computer can send devices
    away **only in an X11 session** because it relies on an OS mouse hook.

## Software KVM alternatives (Barrier / Input-Leap / Deskflow)

Network KVMs: the daemon grabs keyboard AND mouse on the active host and
relays everything over the network; the peer injects it. **[verified]**

Why they do not fit this goal:

- The mouse itself is relayed: extra network latency on every single mouse
  movement, and raw-input games on the peer do not see a real mouse.
- They want to keep their own cursor model, hotkey layers and clipboard;
  wiring a native Easy-Switch switch under them is not their model.
- Their edge hooks and injection paths grew from X11; Wayland support is
  compositor-dependent.

periflow instead copies Flow exactly for the mouse (native channel switch,
zero added latency, works over Bluetooth too) and uses relay only for the
one device that has no radio: the keyboard.

Hardware alternative worth knowing: **DeskHop** (github.com/hrvach/deskhop)
is an RP2040 dongle that sits between your real input devices and two
computers and re-enumerates them on hotkey; it works for any keyboard but is
another box on the desk, and periflow's software approach needs none.

## The keyboard: MonsGeek M1W

What the manual says **[verified]** (monsgeek.eu M1W manual, monsgeek.com
FAQ):

- Modes: Bluetooth 1/2/3 (`Fn+E/R/T`, hold 3s to pair), 2.4 GHz dongle
  (`Fn+Y`), wired (`Fn+U`).
- The "VIA version" of the M1W is QMK-compatible and configurable through
  VIA in wired mode (HID), with MonsGeek's published VIA V3 JSON.

What that means for the design:

- The M1W has no published **software** channel-switch command. Nothing in
  the manual, and the wireless MCU's protocol is not in open QMK, so periflow
  cannot tell it "move to host B" the way it tells the MX Master 3. The Fn
  channel combos are a usable **manual** fallback and the escape hatch when
  a peer dies.
- Therefore keyboard follow = network relay: the host the M1W is physically
  connected to grabs its events and forwards them to the active peer, which
  injects them. This works identically for a wired, dongle or Bluetooth M1W
  and for any other keyboard.
- Possible future enhancement: a QMK firmware patch for the M1W VIA version
  exposing a raw-HID command that switches channels, turning keyboard
  follow into native switching too. Out of scope for the MVP; the relay
  mechanism stays as the fallback. **[assumption]** that the VIA version's
  wireless stack can be commanded from QMK at all.

## The mouse: MX Master 3

- HID++ 4.5, three host channels, ships with a Unifying receiver. **[verified]**
- Setup: pair it to every host on its own channel, either by buying a second
  Unifying receiver (Solaar can pair: `solaar pair`) or by using a Bluetooth
  channel. The receiving host's periflow must know which channel belongs to
  it. **[verified]** (Easy-Switch is the documented pairing mechanism)
- Danger: sending the mouse to a host that is asleep or off parks it on a
  dead channel; only the physical button under the mouse gets it back.
  periflow must health-check the peer before every switch and refuse to
  switch to an unreachable peer. **[verified]** (mxswitch README, "The
  asymmetry worth understanding")

## periflow in one paragraph

Edge detection tracks the raw pointer (no compositor hooks: on Linux read
the mouse's evdev node without grabbing, which works on X11 **and**
Wayland; on macOS and Windows use the OS event hooks). When the pointer
leaves through a configured edge, the active host tells the peer, waits for
an ack that the peer armed its injector and warped its cursor, then sends
the mouse one HID++ `setCurrentHost`. The keyboard (M1W) stays plugged into
its home host, which grabs it and relays events to the active host. Switch
back is the same sequence in the other direction.

## Sources

- Logitech support: What is Logitech Flow (article 1500005634742)
- openlogi.org: /docs/features/flow and /hidpp/features/x1814-change-host
- github.com/marcocosta97/mxswitch (README: framing, feature resolution,
  silent success, the dead-channel asymmetry)
- github.com/pwr-Solaar/Solaar (receiver/usage-page handling; issues #23
  style Flow requests in PixlOne/logiops and Solaar #672)
- monsgeek.eu M1W manual; monsgeek.com FAQ on the VIA version
- github.com/hrvach/deskhop (hardware alternative background)
