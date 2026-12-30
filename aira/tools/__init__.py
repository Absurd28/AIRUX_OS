"""All of AIRA's tools, grouped by sub-agent (8 each to start; the caps are in base.TOOL_CAP)."""
from __future__ import annotations

from ..config import Config
from ..memory.vault import Vault
from . import assistant, control, desktop, dev, hardware, phone, programs, research, security, software, system
from .base import Registry


def build_registry(config: Config, vault: Vault, key_source: str = "", llm=None, pool=None,
                   browser=None) -> Registry:
    reg = Registry()
    system.register(reg)
    security.register(reg)      # Phagos, the antivirus (System agent)
    hardware.register(reg)      # AIRUX Drivers (System agent)
    programs.register(reg)      # volume, music, power, running programs, startup apps (System agent)
    software.register(reg)      # finding, updating and removing packages (System agent)
    desktop.register(reg, browser)
    control.register(reg)       # windows, and reading, pressing and typing in them (Desktop agent)
    dev.register(reg, vault)
    research.register(reg, pool, llm)
    assistant.register(reg, vault, key_source)
    phone.register(reg)         # the paired phone, through AIROX Connect (Assistant agent)
    return reg
