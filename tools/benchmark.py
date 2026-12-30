"""Repeatable synthetic scale benchmark for Site RefGuard (offline, stdlib).

Generates a synthetic site in a temporary directory, scans it several times
and prints machine, Python, file/reference counts, time and peak memory.
Timing runs exclude tracemalloc; memory is measured in a separate run.
This measures this synthetic shape only, not any real project.
"""
import argparse
import json
import os
import platform
try:
    import resource
except ImportError:  # Windows: tracemalloc remains available.
    resource = None
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from refguard.audit import Audit


def build(root: Path, sections=50, pages=40, assets=200, css_files=200,
          refs_per_page=20, css_rules=50, big_css_lines=20000):
    (root / "assets").mkdir(parents=True)
    for i in range(assets):
        (root / "assets" / f"a{i}.png").write_bytes(b"x" * 100)
    for d in range(sections):
        folder = root / f"section{d}"
        folder.mkdir()
        for i in range(pages):
            refs = "".join(
                f'<img src="../assets/a{j % assets}.png">'
                f'<a href="page{(i + 1) % pages}.html#top">x</a>'
                for j in range(refs_per_page // 2))
            (folder / f"page{i}.html").write_text(
                f"<h1 id=top>{d}-{i}</h1>" + refs, encoding="utf-8")
    for i in range(css_files):
        (root / f"s{i}.css").write_text("\n".join(
            f".c{j}{{background:url(assets/a{j % assets}.png)}}"
            for j in range(css_rules)), encoding="utf-8")
    if big_css_lines:
        (root / "big.css").write_text("\n".join(
            f".x{j}{{background:url(assets/a{j % assets}.png)}}"
            for j in range(big_css_lines)), encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", default="run")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--big-css-lines", type=int, default=20000)
    args = parser.parse_args(argv)
    if args.runs < 1 or args.big_css_lines < 0:
        parser.error("--runs must be positive and --big-css-lines nonnegative")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "site"
        build(root, big_css_lines=args.big_css_lines)
        site_bytes = sum(f.stat().st_size for f in root.rglob("*") if f.is_file())
        times = []
        audit = None
        for _ in range(args.runs):
            start = time.perf_counter()
            audit = Audit(root).run()
            times.append(round(time.perf_counter() - start, 3))
        tracemalloc.start()
        Audit(root).run()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        result = {
            "label": args.label,
            "machine": platform.platform(),
            "processor": platform.processor() or "unknown",
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
            "site_bytes": site_bytes,
            "files_scanned": audit.files,
            "references": len(audit.refs),
            "findings": len(audit.findings),
            "times_seconds": times,
            "best_seconds": min(times),
            "tracemalloc_peak_mb": round(peak / 1e6, 1),
            "maxrss_mb": (
                round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                      / (1_000_000 if sys.platform == "darwin" else (1_000_000 / 1024)), 1)
                if resource is not None else None),
        }
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
