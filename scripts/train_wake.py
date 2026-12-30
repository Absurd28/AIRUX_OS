"""Train the detector of AIRA's name from the clips of scripts/wake_clips.py: computer voices only.

    python scripts/train_wake.py [--features]

--features: only work out the sound features and keep them in $AIRUX_WORK/wake/features; the rest is quick.
Writes aira/data/wake_aira.npz and prints how it does on voices it never heard. No download, no account, no graphics card.
"""
from __future__ import annotations

import os
import sys
import time
import wave
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from aira.wake import OURS, STEP, Features  # noqa: E402
from wake_clips import TEST_VOICES  # noqa: E402

RATE, LOOK, LEAD = 16000, 16, 1.6
TIMES = {"yes": 5, "no": 3}
WAKE = Path(os.environ.get("AIRUX_WORK", "/srv/airux-work")) / "wake"
KEPT = WAKE / "features"


def load(f: Path) -> np.ndarray:
    with wave.open(str(f), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32")
    loud = np.flatnonzero(abs(x) > 0.04 * abs(x).max())
    return x[loud[0]:loud[-1]] if len(loud) else x


def music(n: int, rng) -> np.ndarray:
    """Chords with a beat; stands in for real music."""
    t, y = np.arange(n) / RATE, np.zeros(n)
    for f in rng.choice([110, 147, 165, 196, 220, 262, 330, 392, 440, 523], 4, replace=False):
        for k in (1, 2, 3):
            y += np.sin(2 * np.pi * f * k * t + rng.uniform(0, 6)) / k
    return y * (0.6 + 0.4 * np.sign(np.sin(2 * np.pi * rng.uniform(1.5, 2.5) * t))) / 5


def room(x: np.ndarray, rng) -> np.ndarray:
    """The sound of a room: a short tail of echoes."""
    n = int(RATE * rng.uniform(0.08, 0.35))
    ir = rng.normal(0, 1, n) * np.exp(-np.arange(n) / (n / 5)) * rng.uniform(0.02, 0.12)
    ir[0] = 1
    size = 1 << (len(x) + n).bit_length()
    return np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:len(x)]


def dress(x: np.ndarray, rng) -> tuple[np.ndarray, int]:
    """The clip in a room, with sound before and after it. Returns it and the sample where the speaking stops."""
    lead = int(RATE * (LEAD + rng.uniform(0, 0.08)))
    y = np.concatenate([np.zeros(lead), x / (abs(x).max() + 1e-9), np.zeros(int(RATE * 0.5))])
    end = lead + len(x)
    if rng.random() < 0.7:
        y = room(y, rng)
    y = y / abs(y).max()
    if rng.random() < 0.35:
        y += music(len(y), rng) * 10 ** (-rng.uniform(8, 25) / 20)
    y = y * 10 ** (-rng.uniform(3, 28) / 20) + rng.normal(0, 10 ** (-rng.uniform(38, 65) / 20), len(y))
    return np.clip(y, -1, 1) * 32000, end


def features(job: tuple[str, str, int]) -> list[tuple[str, np.ndarray, int]]:
    """The clip in `times` different rooms, worked out once and kept."""
    global _f
    path, kind, times = job
    kept = KEPT / f"{Path(path).parent.name}-{Path(path).stem}-{times}.npz"
    if kept.exists():
        d = np.load(kept)
        return [(kind, d[f"f{i}"], int(d["ends"][i])) for i in range(times)]
    if "_f" not in globals():
        _f = Features()
    rng, x, out = np.random.default_rng(zlib.crc32(Path(path).name.encode())), load(Path(path)), []
    for _ in range(times):
        y, end = dress(x, rng)
        out.append((kind, _f.whole(y).astype("float16"), end // STEP))
    part = kept.with_suffix(".part.npz")
    np.savez(part, ends=[e for _, _, e in out], **{f"f{i}": f for i, (_, f, _) in enumerate(out)})
    part.replace(kept)
    return out


def windows(got) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """All features in one row, where each window ends, and whether it is the name."""
    rows, ends, yes, at = [], [], [], 0
    for kind, f, end in got:
        for i in range(LOOK - 1, len(f)):
            if kind == "no" or i < end - 5:
                ends.append(at + i), yes.append(0)
            elif end - 1 <= i <= end + 3:
                ends.append(at + i), yes.append(1)
        rows.append(f)
        at += len(f)
    return np.concatenate(rows).astype("float32"), np.array(ends), np.array(yes, "float32")


def train(F, ends, yes, steps: int = 6000, batch: int = 256, seed: int = 0):
    rng = np.random.default_rng(seed)
    mean, std = F.mean(0), F.std(0) + 1e-3
    G = (F - mean) / std
    size = [LOOK * 96, 48, 24, 1]
    P = [p for a, b in zip(size, size[1:]) for p in (rng.normal(0, (2 / a) ** 0.5, (a, b)).astype("float32"), np.zeros(b, "float32"))]
    M, V = [np.zeros_like(p) for p in P], [np.zeros_like(p) for p in P]
    pos, neg = np.flatnonzero(yes > 0), np.flatnonzero(yes == 0)
    offs, hard = np.arange(-LOOK + 1, 1), neg
    for t in range(1, steps + 1):
        pick = np.concatenate([rng.choice(pos, batch // 4), rng.choice(neg, batch // 4), rng.choice(hard, batch // 2)])
        x, y = G[ends[pick][:, None] + offs].reshape(batch, -1), yes[pick][:, None]
        drop = (rng.random(x.shape) > 0.2).astype("float32") / 0.8
        x = x * drop
        a1 = np.maximum(x @ P[0] + P[1], 0)
        a2 = np.maximum(a1 @ P[2] + P[3], 0)
        p = 1 / (1 + np.exp(-np.clip(a2 @ P[4] + P[5], -30, 30)))
        d3 = (p - y) / batch
        d2 = (d3 @ P[4].T) * (a2 > 0)
        d1 = (d2 @ P[2].T) * (a1 > 0)
        lr = 1e-3 * min(1, t / 200) * (0.5 * (1 + np.cos(np.pi * t / steps)) + 0.02)
        for i, g in enumerate((x.T @ d1, d1.sum(0), a1.T @ d2, d2.sum(0), a2.T @ d3, d3.sum(0))):
            if i % 2 == 0:
                g = g + 1e-4 * P[i]
            M[i] = 0.9 * M[i] + 0.1 * g
            V[i] = 0.999 * V[i] + 0.001 * g * g
            P[i] -= (lr * (M[i] / (1 - 0.9 ** t)) / (np.sqrt(V[i] / (1 - 0.999 ** t)) + 1e-8)).astype("float32")
        if t % 500 == 0:                       # what it still takes for the name comes up more often
            some = rng.choice(neg, min(20000, len(neg)), replace=False)
            s = judge(P, G, ends[some])
            hard = some[np.argsort(-s)[:2000]]
    return P, mean, std


def judge(P, G, at) -> np.ndarray:
    offs, out = np.arange(-LOOK + 1, 1), []
    for i in range(0, len(at), 4000):
        x = G[at[i:i + 4000][:, None] + offs].reshape(-1, LOOK * 96)
        x = np.maximum(np.maximum(x @ P[0] + P[1], 0) @ P[2] + P[3], 0) @ P[4] + P[5]
        out.append(1 / (1 + np.exp(-np.clip(x[:, 0], -30, 30))))
    return np.concatenate(out) if out else np.zeros(0)


def main() -> None:
    t0, clips = time.perf_counter(), sorted([*(WAKE / "train").glob("*.wav"), *(WAKE / "mixed").glob("*.wav")])
    kind = lambda f: f.name.split("-")[0]
    voice = lambda f: f.name.split("-")[1]
    jobs = [(str(f), kind(f), 4 if voice(f) in TEST_VOICES else TIMES[kind(f)]) for f in clips if f.stat().st_size > 2000]
    KEPT.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(int(os.environ.get("WAKE_JOBS", "4"))) as pool:
        got = list(pool.map(features, jobs, chunksize=8))
    if "--features" in sys.argv:
        print(f"features of {len(jobs)} clips are ready ({time.perf_counter() - t0:.0f} s)")
        return
    test = [voice(Path(j[0])) in TEST_VOICES for j in jobs]
    print(f"{len(clips)} clips, features in {time.perf_counter() - t0:.0f} s", flush=True)
    F, ends, yes = windows([x for g, t in zip(got, test) if not t for x in g])
    got3 = [train(F, ends, yes, seed=s) for s in range(3)]                # three networks from three beginnings; AIRA takes their average
    P, mean, std = [np.stack([g[0][i] for g in got3]) for i in range(6)], got3[0][1], got3[0][2]
    OURS.parent.mkdir(exist_ok=True)
    np.savez(OURS, w1=P[0], b1=P[1], w2=P[2], b2=P[3], w3=P[4], b3=P[5], mean=mean, std=std, look=LOOK)
    print(f"trained in {time.perf_counter() - t0:.0f} s on {int(yes.sum())} windows with the name and {int((yes == 0).sum())} without")
    best: dict[str, list] = {"yes": [], "no": []}
    seconds, wrong = 0.0, {}
    for j, g, t in zip(jobs, got, test):
        if t:
            for k, f, end in g:
                s = np.mean([judge([p[i] for p in P], (f.astype("float32") - mean) / std, np.arange(LOOK - 1, len(f))) for i in range(3)], 0)
                best[k].append(s[end - LOOK - 1:].max() if k == "yes" else s.max())
                seconds += len(f) * 0.08 if k == "no" else 0
                if (best[k][-1] < 0.5) == (k == "yes"):
                    wrong[Path(j[0]).stem] = round(float(best[k][-1]), 2)
    y, n = np.array(best["yes"]), np.array(best["no"])
    print(f"voices it never heard: {len(y)} calls, {len(n)} other pieces ({seconds / 60:.0f} minutes)")
    for c in (0.1, 0.2, 0.35, 0.5, 0.7, 0.9):
        print(f"  from {c}: hears {np.mean(y >= c):.1%} of the calls, wakes for {np.mean(n >= c):.1%} of the others")
    print("  wrong at 0.5:", dict(list(wrong.items())[:40]))


if __name__ == "__main__":
    main()
