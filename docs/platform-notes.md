# Platform notes: macOS and Windows bring-up

periflow's Linux, macOS and Windows backends implement the same input
seam (`periflow/input/__init__.py`) through very different native APIs.
This file is the field manual for the two backends the build host cannot
exercise: what to install, what to grant, and the numbered checklist a
human runs on real hardware the first time. Details that could not be
verified without hardware are marked **[verify on hardware]** and
summarized again at the end.

Both non-Linux backends share one limitation worth stating up front:
their hooks are global. The macOS CGEventTap and the Windows low-level
hooks see every pointing device and every keyboard, so the
`mouse_name_contains` / `keyboard_name_contains` filters of the seam
cannot select one device there. Every software KVM built on these hooks
(Barrier, Input Leap, OpenLogi) has the same property; periflow keeps
the filter on Linux, where the evdev node is per-device.

## macOS

Install line (the wheels are not resolvable from Linux; run this on the
Mac):

```
uv pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa hidapi
```

No extra is declared for macOS in `pyproject.toml` on purpose.

### Accessibility grant

Both CGEventTaps (pointer feed and keyboard source) fail with
`CGEventTapCreate returned None` until the process is granted
Accessibility:

1. Open System Settings, then Privacy & Security, then Accessibility.
2. Click "+" and add the program that runs periflowd. For a daemon
   started from a terminal, that is the terminal app itself
   (Terminal.app, iTerm2, ...); for a packaged build, the periflow
   executable.
3. Toggle the new entry on.
4. Restart periflowd: the permission is checked when the tap is
   created, so a daemon that started before the grant stays broken
   until it restarts.
5. If the keyboard tap still dies with None, check Privacy & Security >
   Input Monitoring and grant the same program there (some macOS
   versions route keystroke taps through that permission instead).
6. Expect macOS to show a "keylogging" warning dialog the first time
   the keyboard tap starts; this is standard for every software KVM.

### Manual verification checklist

Run on real hardware, daemon in the foreground so the log is visible:

1. Pointer feed: move the MX Master 3 and confirm the daemon's edge
   model logs positions across the full desktop, including while a
   mouse button is held (dragged events are tapped too).
2. Warp: switch to this Mac from a peer and confirm the cursor lands at
   the mirrored entry position. Then warp to (100, 100) explicitly and
   check it lands near the top-left of the main display: the tap
   positions and `CGWarpMouseCursorPosition` must share one coordinate
   space (origin top-left, y down). If it lands bottom-left, both
   `MacPointerFeed._handle` and `_warp_mouse` need the flip; that is
   one line each. **[verify on hardware]**
3. Keyboard grab: with a relay active, type on the MonsGeek. The local
   Mac must show nothing anywhere (try TextEdit) and the peer must
   type. Then stop the relay and confirm local typing works again.
4. Modifiers: hold left shift, right shift, left cmd, right cmd, left
   ctrl/alt one at a time plus a letter, and confirm the peer sees the
   correct side of each modifier (flagsChanged carries the side in the
   keycode).
5. Held keys: hold a key, then kill the daemon. The peer must receive
   the key-up (the log shows the release events) and not repeat
   forever.
6. Media keys: press Fn+F1..F3 style volume keys / play-pause on the
   keyboard and confirm the PEER's volume and playback change, not the
   local Mac's. **[verify on hardware]** (the synthesized
   NSSystemDefined event layout is not in a public header; see the
   flagged list below).
7. Caps lock: toggle it on the source machine and check the peer's
   caps state follows. Expect drift if the two machines disagree
   beforehand (see flagged list).
8. NumLock/Clear and the ISO extra key, if the keyboard has them:
   confirm the peer sees Clear and the section key respectively.

### Flagged for this backend

- Tap positions and warp coordinates assumed to share the
  top-left-origin global display space (`CGEventGetLocation` with
  `CGWarpMouseCursorPosition`). Step 2 above checks it.
- Media key injection builds an `NSEventTypeSystemDefined` event with
  subtype 8 and `data1 = (NX_KEYTYPE << 16) | (0xA0/0xB0 << 8)`, posted
  through `CGEventPost`. The NX key types come from IOKit's
  `ev_keymap.h`, but the data1/subtype layout is community-documented
  (it is how every media-key tool on macOS works, but it is not in a
  public header). If media keys do nothing, the constants live in one
  place: `keymaps.mac_media_data1`. **[verify on hardware]**
- The tap point is `kCGSessionEventTap`; suppression works by the
  callback returning `None`, per the CGEventTap documentation.
- Autorepeat is not distinguished: the tap reports repeated keyDowns,
  which are relayed as presses (value 1). The peer's own repeat logic
  handles repeats; a value-2 (EV_KEY autorepeat) never originates here.
- Caps lock arrives as a lock-state flag, so the source emits a single
  event per toggle, not a press/release pair. The peer's caps state can
  drift if the machines started out of sync. Syncing lock state is a
  roadmap item.
- Approximate positions: NumLock maps to Clear (`kVK_ANSI_KeypadClear`),
  PrintScreen to F13, and the ISO extra key to `kVK_ISO_Section`.
  Scroll lock, Insert, Pause and CD-stop have no Apple key and are
  documented omissions in `periflow/input/keymaps.py`.
- The keymap is positional and the kVK_ANSI names assume a US layout:
  relaying preserves key positions, so a non-US keyboard types exactly
  what it would type if plugged into the peer directly.

## Windows

No third-party package: everything is `ctypes` against user32. The
low-level hooks (`WH_MOUSE_LL`, `WH_KEYBOARD_LL`) need no permission.
Some antivirus products flag low-level hooks as keyloggers; if the
daemon cannot install a hook (`SetWindowsHookExW` fails), add an
exclusion for periflowd.

### Manual verification checklist

1. Pointer feed: move the mouse and confirm the daemon logs positions
   across the full desktop, including while a button is held (moves
   arrive as WM_MOUSEMOVE either way).
2. Warp: switch to this PC from a peer and confirm the cursor lands at
   the mirrored entry point. With display scaling above 100%,
   `SetCursorPos` works in virtualized (DPI-scaled) coordinates; the
   daemon's `width/height` config must match what the OS reports, or
   the warp will be off by the scaling factor. **[verify on hardware]**
3. Keyboard grab: with a relay active, type; the local PC must show
   nothing (try Notepad) and the peer must type. Stop the relay and
   confirm local typing returns.
4. Injected events: while relaying, use a local automation tool
   (AutoHotkey or similar). It must keep working locally: events with
   the LLKHF_INJECTED flag pass through instead of being relayed. This
   is also the loop guard for the sink's own SendInput.
5. Modifiers: each side of shift/ctrl/alt plus a letter; the Windows
   key relays as Left/Right GUI. **[verify on hardware]** (the Win
   keys inject as extended scan codes E0 5B/E0 5C).
6. Held keys: hold a key, kill the daemon; the peer must receive the
   key-up and stop repeating.
7. Media keys: volume and play/pause must change the PEER's state.
   **[verify on hardware]**

### Flagged for this backend

- Injection is scan-code driven: `SendInput` with
  `KEYEVENTF_SCANCODE` (+ `KEYEVENTF_EXTENDEDKEY` where the stored scan
  code is 0xE0xx) and `wVk = 0`, so the system derives the key from the
  scan code. The Win keys and the multimedia keys are the two entries
  whose extended scan codes are least often exercised; both are pinned
  in `tests/macwin/test_keymaps_tables.py` against the documented
  values.
- `SetCursorPos` is subject to DPI virtualization (checklist step 2).
- The hook thread owns its message pump (`GetMessageW`); the daemon
  stops it with `PostThreadMessageW(WM_QUIT)`. If a relay hang is ever
  observed at shutdown, the 2 s join timeout in `_LowLevelHook.stop`
  is the place to look.
- Autorepeat, caps-lock state and positional layout behavior match the
  macOS notes above.
- Pause/Break is omitted: its PS/2 make sequence is E1-prefixed and
  multi-byte, which one SendInput scan code cannot express.

## Shared caveats for both sinks

`KeySink.start(caps)` warns and drops caps it cannot inject rather than
refusing the relay, and refuses only when it can inject nothing at all.
Watch for the one-line warning "cannot inject N cap(s)" on the first
relay with a new keyboard: it lists the evdev codes the peer advertised
that the keymap lacks, which is the input for extending
`periflow/input/keymaps.py`.
