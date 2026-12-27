"""Build a Lambda-compatible (Python 3.12, arm64) Hawkeye deployment bundle."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUNDLE_DIR = ROOT / "dist" / "hawkeye-bundle"
REQS = ROOT / "requirements-hawkeye.txt"


def main():
    if BUNDLE_DIR.exists():
        shutil.rmtree(BUNDLE_DIR)
    BUNDLE_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "hawkeye.py", BUNDLE_DIR / "hawkeye.py")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--platform",
            "manylinux2014_aarch64",
            "--implementation",
            "cp",
            "--python-version",
            "3.12",
            "--only-binary=:all:",
            "--target",
            str(BUNDLE_DIR),
            "-r",
            str(REQS),
        ],
        check=True,
    )
    print(f"Built Hawkeye bundle at {BUNDLE_DIR}")


if __name__ == "__main__":
    main()
