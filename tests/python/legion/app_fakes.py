# Create a directory link without requiring Windows developer mode.

import os
import sys
from pathlib import Path

import pytest

if sys.platform == "win32":
    import _winapi


def make_link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
    except PermissionError:
        if os.environ.get("CI"):
            raise
        pytest.skip("this system refuses folder links; CI covers it")
