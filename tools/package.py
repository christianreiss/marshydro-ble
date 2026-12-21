"""Write the current full commit as a source archive and a self-contained Git bundle."""
import gzip
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *map(str, args)], text=True).strip()


def build():
    if git(ROOT, "rev-parse", "--is-shallow-repository") == "true":
        raise SystemExit("The self-contained bundle needs the full Git history.")
    head = git(ROOT, "rev-parse", "--verify", "HEAD^{commit}")
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST, prefix=".package-") as temp_name:
        temp = Path(temp_name)
        tar = temp / "source_tree.tar"
        archive = temp / "icontrol-source.tar.gz"
        bundle = temp / "icontrol.bundle"
        manifest = temp / "SHA256SUMS"
        git(ROOT, "archive", "--format=tar", "--prefix=icontrol/", "-o", tar, head)
        with tar.open("rb") as src, archive.open("wb") as dest:
            with gzip.GzipFile(filename="", mode="wb", fileobj=dest, mtime=0) as compressed:
                shutil.copyfileobj(src, compressed)

        # Even from a detached GitLab checkout, a clone should check out main automatically.
        bare = temp / "export.git"
        git(temp, "init", "--quiet", "--bare", "--initial-branch=main", bare)
        git(bare, "fetch", "--quiet", "--no-tags", str(ROOT), head)
        git(bare, "update-ref", "refs/heads/main", head)
        git(bare, "bundle", "create", bundle, "refs/heads/main", "HEAD")
        git(bare, "bundle", "verify", bundle)
        if git(bare, "rev-parse", "refs/heads/main") != head:
            raise RuntimeError("Unexpected export state")
        lines = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in (archive, bundle)]
        manifest.write_text("".join(lines))
        for path in (archive, bundle, manifest):
            path.replace(DIST / path.name)
    print(f"Commit {head} -> dist/icontrol-source.tar.gz, dist/icontrol.bundle and dist/SHA256SUMS")


if __name__ == "__main__":
    build()
