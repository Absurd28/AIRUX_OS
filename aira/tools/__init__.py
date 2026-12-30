"""All of AIRA's tools, grouped by sub-agent (8 each to start; the caps are in base.TOOL_CAP)."""
from __future__ import annotations

from ..config import Config
from ..memory.vault import Vault
from .base import Registry


def build_registry(config: Config, vault: Vault, key_source: str = "", llm=None, pool=None,
                   browser=None, name: str = "") -> Registry:
    # imported here, so that a module next to this package may use one of its helpers without loading every tool
    from ..talk import Talk
    from ..writer import Writer
    from ..online import Online
    from ..claude_code import Claude
    from ..coding import Coding
    from ..editors import Editors
    from ..projects import Builder
    from . import (asks, assistant, backup, code, control, desktop, dev, document, hardware, ideas, lookup, music, phone, programs, research, security, software, system,
                   watching)
    talk = Talk(vault, Writer(llm, name) if llm is not None else None)
    reg = Registry(talk=talk)
    system.register(reg)
    security.register(reg)      # Phagos, the antivirus (System agent)
    hardware.register(reg)      # AIRUX Drivers (System agent)
    programs.register(reg)      # volume, music, power, running programs, startup apps (System agent)
    software.register(reg)      # finding, updating and removing packages (System agent)
    desktop.register(reg, browser, vault)
    document.register(reg, talk, desktop.delete_path)      # letters, tables, conversions, edits, undo (Desktop agent)
    control.register(reg)       # windows, and reading, pressing and typing in them (Desktop agent)
    dev.register(reg, vault)
    research.register(reg, pool, llm)
    talk.online = Online(vault, llm)
    # Claude's questions get a no until the orchestrator says who to ask
    reg.code = Coding(Claude(lambda folder, what: False), Editors(config.data_dir / "compare"), Builder())
    code.register(reg, reg.code, talk)          # Claude Code, projects, coding apps, builds (Dev agent, read by code)
    music.register(reg, talk)                   # playlists, songs and moods (Desktop agent)
    lookup.register(reg, talk, talk.online)     # questions, research reports, main points (Research agent)
    assistant.register(reg, vault, key_source, talk)
    ideas.register(reg, talk)   # the ideas notebook, spelled names, the diary (Assistant agent)
    backup.register(reg, vault)     # a locked copy of the memory (Assistant agent, read by code)
    watching.register(reg, talk)    # downloads, programs and files to wait for (Assistant agent, read by code)
    phone.register(reg)         # the paired phone, through AIROX Connect (Assistant agent)
    asks.add(reg)               # what is asked before the older tools, in plain words
    return reg
