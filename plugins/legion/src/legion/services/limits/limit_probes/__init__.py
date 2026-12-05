from legion.services.limits._models import LimitRow
from legion.services.limits.limit_probes._native import PROBE_SECONDS, ThrottledError, probe
from legion.services.limits.limit_probes._stdio import ProbeError

__all__ = ["LimitRow", "LimitsError", "PROBE_SECONDS", "ProbeError", "ThrottledError", "probe"]


class LimitsError(Exception):
    pass
