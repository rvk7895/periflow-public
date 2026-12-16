"""Exceptions raised by the net package."""
from __future__ import annotations


class ConnectionClosed(Exception):
    """send() was called on a connection that is shutting down."""
