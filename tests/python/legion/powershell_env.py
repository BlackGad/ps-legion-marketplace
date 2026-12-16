# Windows PowerShell can stall during command discovery even with a per-test
# cache file. NUL disables the on-disk cache while leaving module loading enabled.
WINDOWS_POWERSHELL_CACHE_PATH = "NUL"
