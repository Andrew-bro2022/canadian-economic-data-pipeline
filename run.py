"""Install the pinned dependency in a local environment and run the pipeline."""

import os
from pathlib import Path
import subprocess
import sys
import venv


ROOT = Path(__file__).resolve().parent


def main():
    if sys.version_info < (3, 11):
        sys.exit("Python 3.11 or later is required.")
    environment = ROOT / ".venv"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(environment)
    requirements = ROOT / "requirements.txt"
    stamp = environment / "installed-requirements.txt"
    if not stamp.exists() or stamp.read_bytes() != requirements.read_bytes():
        install = [str(python), "-m", "pip", "install", "-r", str(requirements)]
        if (ROOT / ".wheels").is_dir():
            install.extend(["--no-index", "--find-links", str(ROOT / ".wheels")])
        subprocess.run(install, check=True)
        stamp.write_bytes(requirements.read_bytes())
    return subprocess.call([str(python), str(ROOT / "pipeline.py"), *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())
