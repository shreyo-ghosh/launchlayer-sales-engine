"""Build a reproducible ARM64 media layer from two pinned wheels."""
import hashlib
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

expected = {"imageio_ffmpeg": "1d47bebd83d2c5fc770720d211855f208af8a596c82d17730aa51e815cdee6dc",
            "pillow": "eb76541cba2f958032d79d143b98a3a6b3ea87f0959bbe256c0b5e416599fd5d"}
target = Path(__file__).resolve().parents[1]/"infra/media-layer.zip"
with ZipFile(target,"w") as out:
    for package, digest in expected.items():
        wheel, = Path(sys.argv[1]).glob(package+"-*.whl")
        if hashlib.sha256(wheel.read_bytes()).hexdigest()!=digest:
            raise ValueError("Unexpected wheel hash")
        with ZipFile(wheel) as archive:
            for name in sorted(archive.namelist()):
                if name.endswith("/"):
                    continue
                binary = "/binaries/ffmpeg-linux-" in name
                entry = ZipInfo("bin/ffmpeg" if binary else "python/"+name)
                entry.create_system = 3
                entry.external_attr = (0o100755 if binary else 0o100644)<<16
                out.writestr(entry,archive.read(name),compress_type=ZIP_DEFLATED)
print(target.stat().st_size)
