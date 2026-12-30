import os
import sys

NO_CWD_EXE = "NODEFAULTCURRENTDIRECTORYINEXEPATH"
ADDED_NO_CWD_EXE = "LEGION_ADDED_NO_CWD_EXE"

if sys.platform == "win32" and NO_CWD_EXE not in os.environ:
    os.environ[NO_CWD_EXE] = "1"
    # Detached Legion processes inherit the setting and who added it.
    os.environ[ADDED_NO_CWD_EXE] = "1"
