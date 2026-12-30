"""What AIRA asks before the older tools that need a yes, in plain words: for the card on the screen or phone, and to say aloud.

The newer tools bring theirs along (Tool.describe). The words only repeat what the call holds; nothing here decides anything.
"""
from __future__ import annotations

from typing import Callable

from .base import Registry, expand, truncate
from .places import short


def _p(path: str) -> str:
    try:
        return short(expand(path))
    except Exception:
        return path


def _name(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1] or path


def _service(a: dict) -> tuple[str, str]:
    return f"{a['action']} the service {a['name']}\nThis needs administrator rights.", f"{a['action']} the service {a['name']}"


def _write(a: dict) -> tuple[str, str]:
    how = "add to" if a.get("append") else "replace what is in" if expand(a["path"]).exists() else "write"
    return f"{how} {_p(a['path'])}:\n{truncate(a['content'], 600)}", f"{how} {_name(a['path'])}"


def _move(a: dict) -> tuple[str, str]:
    return f"move {_p(a['source'])}\nto {_p(a['destination'])}, and replace what is there", f"move {_name(a['source'])} over another file"


def _command(a: dict) -> tuple[str, str]:
    return f"run this command{' in ' + _p(a['cwd']) if a.get('cwd') else ''}:\n{a['command']}", "run the command that's on the screen"


def _container(a: dict) -> tuple[str, str]:
    did = {"rm": "delete", "stop": "stop", "start": "start"}.get(a["action"], a["action"])
    return f"{did} the container {a.get('name', '')}", f"{did} the container {a.get('name', '')}"


def _env(a: dict) -> tuple[str, str]:
    if a.get("action") == "install":
        return f"install {a.get('package', '')} from the internet into {_p(a.get('path', ''))}", f"install {a.get('package', '')} into that Python environment"
    return f"{a.get('action')} the Python environment {_p(a.get('path', ''))}", f"{a.get('action')} a Python environment"


def _security(a: dict) -> tuple[str, str]:
    if a["action"] == "quarantine":
        return f"lock away {_p(a.get('path', ''))}, so that it can't do harm. It can be put back", f"lock away {_name(a.get('path', ''))}"
    if a["action"] == "restore":
        return f"put back a file that Phagos found dangerous (number {a.get('id', '?')})", "put back a file that Phagos found dangerous"
    return f"{a['action'].replace('_', ' ')} with Phagos", f"{a['action'].replace('_', ' ')} with Phagos"


def _hardware(a: dict) -> tuple[str, str]:
    did = a["action"].replace("_", " ") + (f" for {a['category']}" if a.get("category") else "")
    return f"{did}\nThis needs administrator rights.", did


def _phone(a: dict) -> tuple[str, str]:
    if a["action"] == "send_file":
        return f"send {_p(a.get('path', ''))} to your phone", f"send {_name(a.get('path', ''))} to your phone"
    return f"{a['action'].replace('_', ' ')} on your phone", f"{a['action'].replace('_', ' ')} on your phone"


def _browser(a: dict) -> tuple[str, str]:
    act, what = a.get("action", ""), a.get("url") or a.get("query") or a.get("text") or a.get("target") or ""
    if act == "search":
        return f"search the web in the browser for:\n{what}", f"search the web for {what}"
    if act == "open":
        return f"open in the browser:\n{what}", "open that page in the browser"
    return f"{act.replace('_', ' ')} in the browser{': ' + str(what) if what else ''}", f"{act.replace('_', ' ')} something in the browser"


ASKS: dict[str, Callable[[dict], tuple[str, str]]] = {
    "service_control": _service,
    "install_package": lambda a: (f"install {a['name']} from Debian\nThis needs administrator rights.", f"install {a['name']}"),
    "security": _security,
    "hardware": _hardware,
    "write_file": _write,
    "move_path": _move,
    "delete_path": lambda a: (f"move {_p(a['path'])} to the trash", f"put {_name(a['path'])} in the trash"),
    "browser": _browser,
    "clipboard": lambda a: (f"put this in the clipboard:\n{truncate(str(a.get('text', '')), 600)}", "change the clipboard"),
    "run_command": _command,
    "containers": _container,
    "python_env": _env,
    "arxiv_search": lambda a: (f"search arXiv for:\n{a['query']}", f"search arXiv for {a['query']}"),
    "fetch_page": lambda a: (f"open this web page:\n{a['url']}", "open a web page"),
    "jupyter": lambda a: (f"{a['action']} {_p(a.get('path', ''))} in Jupyter", f"{a['action']} {_name(a.get('path', ''))} in Jupyter"),
    "forget": lambda a: (f"forget everything about: {a['topic']}\nThis can't be undone.", f"forget everything about {a['topic']}"),
    "phone": _phone,
}


def add(reg: Registry) -> None:
    for name, ask in ASKS.items():
        t = reg.get(name)
        if t is not None and t.describe is None:
            t.describe = ask
