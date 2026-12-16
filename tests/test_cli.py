"""Tests for the periflow CLI's argument handling.

The daemon itself never runs here; these pin the argv normalization that
the periflowd entry point and the systemd unit depend on (the unit starts
`periflowd --config PATH`, which must resolve to the daemon subcommand).
"""
from __future__ import annotations

import sys

import pytest

from periflow import cli


def normalize(argv, invoked="periflowd"):
    """Call cli._normalize_daemon_argv with a controlled program name."""
    old_argv = sys.argv
    try:
        sys.argv = [f"/home/rvk7895/.local/bin/{invoked}"] + (
            list(argv) if argv is not None else []
        )
        return cli._normalize_daemon_argv(None)
    finally:
        sys.argv = old_argv


def test_bare_periflowd_runs_the_daemon():
    assert normalize([]) == ["daemon"]


def test_periflowd_with_config_flag_injects_the_daemon_subcommand():
    assert normalize(["--config", "/home/x/periflow.toml"]) == [
        "daemon",
        "--config",
        "/home/x/periflow.toml",
    ]


def test_periflowd_keeps_real_subcommands():
    assert normalize(["status"]) == ["status"]
    assert normalize(["switch", "mac"]) == ["switch", "mac"]


def test_periflowd_passes_global_flags_through():
    # --version and help stay top-level, never hijacked as daemon flags.
    assert normalize(["--version"]) == ["--version"]
    assert normalize(["-h"]) == ["-h"]


def test_plain_periflow_is_never_redirected_to_the_daemon():
    assert normalize(["--config", "/x.toml"], invoked="periflow") == ["--config", "/x.toml"]
    assert normalize(["status"], invoked="periflow") == ["status"]


def test_explicit_argv_is_used_as_given():
    # An explicit argv bypasses the entry-point sniffing entirely.
    assert cli._normalize_daemon_argv(["status"]) == ["status"]


def test_version_flag_exits_zero(capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(["--version"])
    assert caught.value.code == 0
    assert "periflow" in capsys.readouterr().out


def test_daemon_with_missing_config_reports_and_exits_two(capsys):
    code = cli.main(["daemon", "--config", "/nonexistent/periflow.toml"])
    assert code == 2
    assert "config error" in capsys.readouterr().err


def test_daemon_normalize_feeds_a_valid_parse(tmp_path, monkeypatch):
    """End to end: periflowd --config PATH parses like `daemon --config PATH`."""
    config = tmp_path / "periflow.toml"
    config.write_text(
        '[host]\nname = "t"\nwidth = 100\nheight = 100\nkeyboard_attached = true\n'
        '[auth]\ntoken = "0123456789abcdef0123456789abcdef"\n'
        '[mouse]\nname_contains = "m"\nchannel = 1\n'
        '[keyboard]\nname_contains = "k"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(cli, "_run_daemon", lambda cfg: 0)
    code = cli.main(["daemon", "--config", str(config)])
    assert code == 0
