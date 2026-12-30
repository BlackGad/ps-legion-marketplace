import os
import sys

NO_CWD_EXE = "NODEFAULTCURRENTDIRECTORYINEXEPATH"
NO_CWD_EXE_VALUE = "legion"

if sys.platform == "win32" and NO_CWD_EXE not in os.environ:
    os.environ[NO_CWD_EXE] = NO_CWD_EXE_VALUE
