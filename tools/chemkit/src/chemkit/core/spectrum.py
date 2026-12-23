"""Deterministic spectrum parser (.csv/.xy/.tsv/.jdx), baseline subtraction, peak picking, and spacing scan."""
from pathlib import Path
import re

from chemkit.core.mass import scan_homologous_steps


def _parse_xy_lines(text: str) -> tuple[list[float], list[float]]:
    xs, ys = [], []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "//", ";")):
            continue
        parts = re.split(r"[\s,;]+", line)
        if len(parts) < 2:
            continue
        try:
            x, y = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        xs.append(x)
        ys.append(y)
    return xs, ys


def _parse_jdx(text: str) -> tuple[list[float], list[float]]:
    xs, ys = [], []
    in_xy = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.upper().startswith("##XYDATA") or line.upper().startswith("##PEAK TABLE"):
            in_xy = True
            continue
        if line.startswith("##END"):
            break
        if not in_xy or line.startswith("##"):
            continue
        # Handle (X,Y) pairs separated by spaces or semicolons
        for pair in re.split(r"[;]+", line):
            nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", pair)
            if len(nums) >= 2:
                xs.append(float(nums[0]))
                ys.append(float(nums[1]))
    return xs, ys


def load_spectrum(path: str | Path) -> tuple[list[float], list[float]]:
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    if p.suffix.lower() in (".jdx", ".dx"):
        xs, ys = _parse_jdx(text)
    else:
        xs, ys = _parse_xy_lines(text)
    if len(xs) < 3:
        raise ValueError(f"谱图有效数据点不足（仅 {len(xs)} 点）")
    pairs = sorted(zip(xs, ys), key=lambda kv: kv[0])
    return [a for a, _ in pairs], [b for _, b in pairs]


def subtract_baseline(ys: list[float], *, window: int = 11) -> list[float]:
    """Rolling minimum baseline subtraction (pure stdlib, deterministic)."""
    n = len(ys)
    half = max(1, window // 2)
    base = [min(ys[max(0, i - half): min(n, i + half + 1)]) for i in range(n)]
    return [max(0.0, y - b) for y, b in zip(ys, base)]


def pick_peaks(
    xs: list[float],
    ys: list[float],
    *,
    rel_prominence: float = 0.05,
    max_peaks: int = 30,
    subtract: bool = True,
) -> dict:
    proc = subtract_baseline(ys) if subtract else list(ys)
    ymax = max(proc) if proc else 0.0
    if ymax <= 0:
        return {"points": len(xs), "peaks": [], "homologous": {}}
    thresh = ymax * rel_prominence
    peaks = []
    for i in range(1, len(proc) - 1):
        if proc[i] >= thresh and proc[i] >= proc[i - 1] and proc[i] > proc[i + 1]:
            peaks.append({
                "x": round(xs[i], 5),
                "intensity": round(proc[i], 4),
                "rel_pct": round(proc[i] / ymax * 100.0, 2),
            })
    peaks.sort(key=lambda p: -p["intensity"])
    top_peaks = sorted(peaks[:max_peaks], key=lambda p: p["x"])
    homologous = scan_homologous_steps([p["x"] for p in top_peaks]) if len(top_peaks) >= 2 else {}
    return {
        "points": len(xs),
        "x_range": [round(xs[0], 4), round(xs[-1], 4)],
        "peak_count": len(top_peaks),
        "peaks": top_peaks,
        "homologous": homologous.get("matched_steps", []),
    }


def analyze_spectrum_file(path: str | Path, *, rel_prominence: float = 0.05, max_peaks: int = 30) -> dict:
    xs, ys = load_spectrum(path)
    res = pick_peaks(xs, ys, rel_prominence=rel_prominence, max_peaks=max_peaks)
    res["file"] = str(Path(path).name)
    return res
