from contextvars import ContextVar

# A uv command can change the running environment even if it fails.
tool_environment_retired = ContextVar("tool_environment_retired", default=False)
