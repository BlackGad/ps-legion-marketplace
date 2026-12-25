from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import CodeType

from legion.core._plugin import skill_file


class PartSource(SourceFileLoader):
    # A skill update can keep both the size and the timestamp of a file.
    def get_code(self, fullname: str) -> CodeType:
        path = Path(self.get_filename(fullname))
        source = skill_file(path.parent, path.name)
        return self.source_to_code(source.read_bytes(), str(path))
