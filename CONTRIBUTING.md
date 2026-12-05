# Contributing to AIRUX

Thanks for helping. AIRUX is built by one person so far, and every bug report, test on a new laptop and
pull request makes it better for the next person.

Ways to help, from easiest to hardest:

- **Try it on your hardware.** Boot the [live ISO](https://bytedock.pages.dev/download/) from a USB stick
  ([guide](docs/USB.md)) and tell us what worked and what didn't. Real-hardware results are the thing
  AIRUX needs most (see the Roadmap in the [README](README.md#%EF%B8%8F-roadmap)).
- **Report a bug** or **suggest a feature** with the [issue forms](https://github.com/Absurd28/AIRUX_OS/issues/new/choose).
- **Improve the docs**: anything that confused you is worth a fix.
- **Send a pull request**: look for issues labelled
  [`good first issue`](https://github.com/Absurd28/AIRUX_OS/labels/good%20first%20issue) or
  [`help wanted`](https://github.com/Absurd28/AIRUX_OS/labels/help%20wanted).

**Security problems do not go in public issues.** See [SECURITY.md](SECURITY.md).

## Set up and run the tests

You need **Debian 13 (trixie)**: a real machine, a VM, or WSL2 on Windows. CI runs in the same
`debian:trixie` image with Python 3.13 ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

```bash
sudo apt install git python3 python3-venv
# the browser and shell tests drive Debian's Chromium; Playwright's bundled Node needs libatomic1
sudo apt install chromium libatomic1
# the lint checks
sudo apt install shellcheck desktop-file-utils

git clone https://github.com/Absurd28/AIRUX_OS.git && cd AIRUX_OS
sudo mkdir -p /srv/airux-work && sudo chown "$USER" /srv/airux-work
python3 -m venv /srv/airux-work/venv
/srv/airux-work/venv/bin/pip install -r requirements.lock -r requirements-dev.lock
```

Run the same checks CI runs on every pull request:

```bash
/srv/airux-work/venv/bin/python -m pytest -q tests/unit   # unit tests
scripts/ci_lint.sh       # line endings, shellcheck, Python/JSON/TOML, .desktop launchers
```

That is all most changes need. Building the inference engines, downloading the models (about 11 GB),
building the `.deb` packages and the ISO, and testing the image in QEMU are in
[Build from source](README.md#%EF%B8%8F-build-from-source), steps 3, 4, 6 and 7. They need a GPU or a lot
of disk and time, so CI does not run them; say in your pull request if you ran them.

**Line endings:** files use LF. If you edit on Windows, make sure your editor does not save CRLF, or
`scripts/ci_lint.sh` fails (and shell scripts break in Linux).

## Report a bug well

Use the [bug report form](https://github.com/Absurd28/AIRUX_OS/issues/new?template=bug_report.yml). A
good report lets someone else see the bug on their own machine:

1. **Search first**: the bug may already be reported, or listed in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
2. **Steps**: what you did, from boot or login, one step per line. For AIRA, quote what you said or
   typed.
3. **Expected and actual**: what you thought would happen, and what did (the exact error text, or a
   screenshot).
4. **Version and hardware**: the output of `cat /etc/os-release` and `dpkg -s aira | grep Version`;
   live ISO or installed; laptop or PC model, CPU, RAM and GPU. **AIRUX Drivers** can save a hardware
   report you can attach.
5. **Logs**, for example:

   ```bash
   journalctl -b -u aira-llm -u aira-stt -u aira-embed      # AIRA's model services
   journalctl --user -b -u aira-reminderd -u aira-briefing  # reminders and the login briefing
   ```

   AIRA's action log is `~/.local/share/aira/actions.jsonl`. **Read logs before you paste them:**
   they can contain file names, commands and things you said to AIRA. Remove anything private.

One bug per issue, please.

## Send a pull request

1. For anything bigger than a small fix, open an issue first so we can agree on the approach.
2. Fork the repository and create a branch from `main`.
3. Keep the change focused: one fix or feature per pull request.
4. Add or update tests in `tests/unit` for what you changed. **New AIRA tools must declare their
   risks** so the permission broker can protect users, and must come with tests.
5. Never let a risky action (delete, overwrite, install, root, network changes, sending anything off
   the machine) run without the user's confirmation, and never weaken the grounding guard. These
   rules are enforced in code; a change that bypasses them will not be merged.
6. Run the tests and `scripts/ci_lint.sh` (above).
7. Write commit messages like the existing history: a short summary of what changed
   (for example *"USB guide: the ISO is 4.66 GB now"*), and more detail below it if needed.
8. Open the pull request: say what it changes and why, how you tested it, and link the issue
   (`Fixes #123`). CI must pass before it can be merged.
9. New third-party code or files must have a licence compatible with MIT, and go into
   [LICENSES.md](LICENSES.md).

Reviews may ask for changes; that is normal, not a rejection.

## Licence

AIRUX is released under the [MIT License](LICENSE). By sending a contribution you agree that it is
released under the same licence, and that you have the right to submit it. You keep the copyright to
your work.

## Get featured on ByteDock

People whose contributions are accepted (code, docs, bug reports that lead to a fix, or hardware test
results) can be featured on ByteDock, the app store where AIRUX is listed. See
[bytedock.pages.dev/contribute](https://bytedock.pages.dev/contribute/).
