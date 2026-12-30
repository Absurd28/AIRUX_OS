#!/usr/bin/env python3
"""Phase 10 check: AIRA's new skills on the real Plasma desktop, in QEMU. Run as root.

  phase10_check.py            boot the ISO and run tests/phase10_{notes,look,code,ears,desk}.py in the user's session
  phase10_check.py notes      only that one, or several of them
  phase10_check.py --patch    the same with this checkout's code and the packages an older ISO lacks
  --keep                      leave the VM running

AIRA's model services are stopped in the VM: these skills need none, and it then fits beside other work.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
import desktop_check as dc  # noqa: E402
import phase8_check as p8  # noqa: E402

vm, D, sh = p8.vm, p8.D, p8.sh
PACKAGES = ("fpdf2", "python-docx", "xlsxwriter", "lxml", "pillow", "fonttools")
PARTS = ("notes", "look", "code", "ears", "desk")          # desk ends by locking the screen
NEEDS = "elisa poppler-utils gir1.2-atspi-2.0 at-spi2-core playerctl wireplumber python3-dbus python3-gi"


def boot() -> None:
    vm.stop(D)
    time.sleep(1)
    for f in ("p10.qcow2", "OVMF_VARS.fd", "audio.wav"):
        (D / f).unlink(missing_ok=True)
    vm.start(D, p8.ISO, D / "p10.qcow2", "cd", mem=3584, cpus=3)
    print(f"live system booted; guest agent after {p8.wait_agent(400):.0f}s", flush=True)
    sh("systemctl stop aira-llm aira-embed aira-stt; systemctl mask --runtime aira-llm aira-embed aira-stt")


def patch() -> None:
    tar = p8.WORK / "phase10" / "app.tar.gz"
    tar.parent.mkdir(exist_ok=True)
    subprocess.run(["tar", "-C", str(REPO), "--exclude=__pycache__", "-czf", str(tar), "aira"], check=True)
    vm.put(D, tar, "/tmp/app.tar.gz")
    sh("cd /opt/aira/app && tar xzf /tmp/app.tar.gz && chmod -R a+rX .")
    ext = "/usr/share/airox-code/resources/app/extensions/aira"
    for f in ("extension.js", "src/home.js"):
        vm.put(D, REPO / "airox-code/extension/aira" / f, f"{ext}/{f}")
    sh(f"chmod -R a+rX {ext}")
    vm.put(D, REPO / "packaging/systemd/user/aira-listener.service", "/usr/lib/systemd/user/aira-listener.service")
    for f in ("silero_vad_16k_op15.onnx", "melspectrogram.onnx", "embedding_model.onnx"):
        vm.put(D, p8.WORK / "models" / f, f"/opt/aira/models/{f}")
    sh("for i in 1 2 3 4 5 6 7 8; do getent hosts deb.debian.org >/dev/null && break; sleep 3; done")
    r = sh(f"apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-upgrade {NEEDS} 2>&1 | tail -1", timeout=240)
    print("added:", r["out"].strip())
    pins = [l for l in (REPO / "requirements.lock").read_text().splitlines() if l.split("==")[0] in PACKAGES]
    r = sh(f"python3 -m venv --upgrade-deps /tmp/pipvenv >/dev/null; /tmp/pipvenv/bin/pip --python /opt/aira/venv/bin/python install -q {' '.join(pins)} 2>&1 | tail -2",
           timeout=240)
    print("python packages:", r["out"].strip() or "ok")


def main() -> int:
    if not vm.ping(D):
        boot()
    if "--patch" in sys.argv:
        patch()
    env, end = "", time.monotonic() + 120
    while not env and time.monotonic() < end:
        env = dc.session_env()
        time.sleep(0 if env else 3)
    if not env:
        print("FAIL: no Plasma session")
        return 1
    sh("loginctl unlock-sessions")
    done = {}
    for part in [p for p in PARTS if p in sys.argv] or PARTS:
        if part == "ears":
            sh("systemctl unmask --runtime aira-stt; systemctl start aira-stt")
        vm.put(D, REPO / "tests" / f"phase10_{part}.py", f"/tmp/phase10_{part}.py")
        r = dc.as_user(env, f"PYTHONPATH=/tmp /usr/lib/aira/run phase10_{part}", timeout=280)
        print(r["out"], r["err"][-1500:])
        done |= json.loads(r["out"].rsplit("PHASE10 ", 1)[1]) if "PHASE10 " in r["out"] else {f"{part}_ran": False}
    if "--keep" not in sys.argv:
        vm.stop(D)
    bad = [k for k, ok in done.items() if not ok]
    print(f"{'PASS' if done and not bad else 'FAIL'}: {len(done) - len(bad)} of {len(done)} skills{'; failed: ' + ', '.join(bad) if bad else ''}")
    return 0 if done and not bad else 1


if __name__ == "__main__":
    sys.exit(main())
