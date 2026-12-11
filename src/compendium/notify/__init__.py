"""arca-notify: one ``send()`` API, one durable dispatch queue, OpenSMTPD
MDA ingress (notify pack, Task 5)."""

from .queue import DispatchQueue

__all__ = ["DispatchQueue"]
