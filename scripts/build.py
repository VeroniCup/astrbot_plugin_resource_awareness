"""Build a small, deterministic AstrBot installation ZIP. Does not publish."""

import hashlib
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build(destination=None):
    version = re.search(r"^version: ([0-9.]+)$", (ROOT / "metadata.yaml").read_text(), re.M)[1]
    destination = Path(destination) if destination else ROOT / "dist"
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / f"astrbot_plugin_resource_awareness-{version}.zip"
    paths = [
        ROOT / name
        for name in (
            "__init__.py",
            "main.py",
            "metadata.yaml",
            "_conf_schema.json",
            "requirements.txt",
            "README.md",
            "README_EN.md",
            "DEVELOPMENT.md",
            "DEPLOYMENT_PLAN_0.2.2.md",
            "CHANGELOG.md",
            "CONTRIBUTING.md",
            "RELEASE_NOTES_0.2.2.md",
        )
    ]
    paths += sorted((ROOT / "resource_state").glob("*.py"))
    if (ROOT / "LICENSE").exists():
        paths.append(ROOT / "LICENSE")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(paths):
            info = zipfile.ZipInfo(
                f"astrbot_plugin_resource_awareness/{path.relative_to(ROOT).as_posix()}",
                (2026, 1, 1, 0, 0, 0),
            )
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes())
    with zipfile.ZipFile(target) as archive:
        assert archive.testzip() is None
        assert len(archive.namelist()) == len(paths)
    assert target.stat().st_size < 16 * 1024 * 1024
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".zip.sha256").write_text(f"{digest}  {target.name}\n")
    return target


if __name__ == "__main__":
    print(build())
