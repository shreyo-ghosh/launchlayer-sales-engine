"""Build a Lambda-compatible (Python 3.12, arm64) Hawkeye deployment bundle."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUNDLE_DIR = ROOT / "dist" / "hawkeye-bundle"
REQS = ROOT / "requirements-hawkeye-arm64.txt"


def main():
    if BUNDLE_DIR.exists():
        shutil.rmtree(BUNDLE_DIR)
    BUNDLE_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "hawkeye.py", BUNDLE_DIR / "hawkeye.py")
    for name in ("managed_review", "cloud_voice", "review_voice", "hosted_review_intake",
                 "owner_voice_queue", "render_owner_voice"):
        shutil.copy2(ROOT.parent / "launchlayer-operations" / (name + ".py"), BUNDLE_DIR)
    shutil.copy2(ROOT.parent / "thor" / "final_media_review.py", BUNDLE_DIR)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps", "--no-compile", "--require-hashes",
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
    # pip generates host-dependent entry points and RECORD paths.
    for path in BUNDLE_DIR.glob("*.dist-info/RECORD"):
        path.unlink()
    for directory in ("bin", "Scripts"):
        scripts = BUNDLE_DIR / directory
        if scripts.is_dir():
            shutil.rmtree(scripts)
    print(f"Built Hawkeye bundle at {BUNDLE_DIR}")


if __name__ == "__main__":
    main()
