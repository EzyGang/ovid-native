import os
import shutil
from pathlib import Path


def find_program(name: str, *, outside: Path, search_path: str | None = None) -> Path | None:
    """Find an installed program that the files of the folder `outside` cannot replace.

    The search uses only the absolute entries of `search_path`, which defaults to `PATH`. An empty or a relative entry
    names the working directory or a folder in it, and Windows searches the working directory before `PATH`.
    """
    entries = os.environ.get('PATH', os.defpath) if search_path is None else search_path
    folder = outside.resolve()
    for entry in entries.split(os.pathsep):
        if not Path(entry).is_absolute():
            continue
        # With a folder in the name, `which` does not add the working directory on Windows.
        found = shutil.which(os.path.join(entry, name))
        if found is None:
            continue
        locations = (Path(entry).resolve(), Path(found).resolve())
        if not any(location.is_relative_to(folder) for location in locations):
            return Path(found)

    return None
