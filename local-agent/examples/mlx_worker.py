"""Preserve the original replay entry point for separately installed MLX."""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "tod_local" / "mlx_worker.py"),
        run_name="__main__",
    )
