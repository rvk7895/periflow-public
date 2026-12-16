"""The periflow command line: the daemon and its control client.

  periflowd [--config PATH]     run the daemon (also: periflow daemon)
  periflow status               ask the local daemon for its state
  periflow switch PEER          send the devices to one peer, edgeless

The client commands find the daemon through the state file the daemon
publishes ($XDG_STATE_HOME/periflow/periflowd.json) and speak Admin/AdminOk
over the loopback control listener with the same shared token.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
from pathlib import Path

from periflow import __version__, messages
from periflow.config import Config, ConfigError, load_config
from periflow.daemon import state_file_path
from periflow.net import ConnectionConfig, PeerConnection

CONTROL_TIMEOUT_S = 5.0


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "periflow" / "periflow.toml"


def _normalize_daemon_argv(argv: list[str] | None) -> list[str]:
    """periflowd runs the daemon: bare, or with a leading --config flag.

    periflowd is the same main() as periflow. When it is invoked with no
    arguments, or with --config first (the systemd unit's ExecStart form),
    inject the "daemon" subcommand so both spellings work. Anything else -
    a real subcommand, --version, -h - passes through untouched.
    """
    if argv is None:
        argv = sys.argv[1:]
    argv = list(argv)
    invoked = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else ""
    if invoked == "periflowd":
        if not argv:
            return ["daemon"]
        if argv[0] == "--config":
            return ["daemon", *argv]
    return argv


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="periflow", description="Flow-style peripheral switching."
    )
    parser.add_argument("--version", action="version", version=f"periflow {__version__}")
    sub = parser.add_subparsers(dest="command")

    daemon = sub.add_parser("daemon", help="run the switching daemon")
    daemon.add_argument("--config", type=Path, default=default_config_path())

    status = sub.add_parser("status", help="show the local daemon's state")
    status.add_argument("--config", type=Path, default=default_config_path())

    switch = sub.add_parser("switch", help="manually send the devices to a peer")
    switch.add_argument("peer")
    switch.add_argument("--config", type=Path, default=default_config_path())

    args = parser.parse_args(_normalize_daemon_argv(argv))

    if args.command == "daemon":
        return _run_daemon(args.config)
    if args.command == "status":
        return _control(args.config, "status", "")
    if args.command == "switch":
        return _control(args.config, "switch", args.peer)
    parser.print_help()
    return 0


def _load(config_path: Path) -> Config | None:
    try:
        return load_config(config_path)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return None


def _run_daemon(config_path: Path) -> int:
    config = _load(config_path)
    if config is None:
        return 2
    # Without this, Python's logging defaults to WARNING and the whole
    # switch sequence (edge fires, Switch sent, devices sent, relay armed)
    # is invisible in the journal.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    from periflow.daemon import Daemon

    daemon = Daemon(config)

    async def run_until_signalled() -> None:
        # systemd and launchd stop services with SIGTERM; without a handler
        # Python dies on the spot, sends no Bye and leaves the state file.
        loop = asyncio.get_running_loop()
        try:
            loop.add_signal_handler(signal.SIGTERM, daemon._stopped.set)
        except (NotImplementedError, AttributeError):
            pass  # Windows: no add_signal_handler
        await daemon.run()

    try:
        asyncio.run(run_until_signalled())
    except KeyboardInterrupt:
        pass
    return 0


def _control(config_path: Path, action: str, arg: str) -> int:
    config = _load(config_path)
    if config is None:
        return 2
    try:
        state = json.loads(state_file_path().read_text(encoding="utf-8"))
        port = int(state["control_port"])
    except (OSError, ValueError, KeyError):
        print(
            "periflowd is not running (no state file at"
            f" {state_file_path()}); start it with: periflowd",
            file=sys.stderr,
        )
        return 3
    try:
        text = asyncio.run(_control_call(config.token, port, action, arg))
    except (TimeoutError, OSError) as exc:
        print(f"the daemon did not answer: {exc}", file=sys.stderr)
        return 4
    print(text)
    return 0


async def _control_call(token: str, port: int, action: str, arg: str) -> str:
    """Dial the control listener, ask one thing, print the reply."""
    conn = PeerConnection(
        ConnectionConfig(
            local_name="periflow-cli",
            local_width=0,
            local_height=0,
            token=token,
            address=f"127.0.0.1:{port}",
        )
    )
    loop = asyncio.get_running_loop()
    reply: asyncio.Future = loop.create_future()

    def on_message(msg: object) -> None:
        if isinstance(msg, messages.AdminOk) and not reply.done():
            reply.set_result(msg.text)

    conn.on_message(on_message)
    runner = asyncio.create_task(conn.start())
    await conn.send(messages.Admin(action=action, arg=arg))
    try:
        return await asyncio.wait_for(reply, CONTROL_TIMEOUT_S)
    finally:
        await conn.close()
        try:
            await asyncio.wait_for(runner, CONTROL_TIMEOUT_S)
        except TimeoutError:
            runner.cancel()


if __name__ == "__main__":
    raise SystemExit(main())
