class SessionRemovedError(ValueError):
    def __init__(self, session_id: str) -> None:
        super().__init__(f"Session {session_id} was removed.")
