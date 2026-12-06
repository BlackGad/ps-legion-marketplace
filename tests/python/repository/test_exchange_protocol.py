from legion.core import _exchange_archive as exchange


def test_exchange_shape_is_pinned_to_protocol_one() -> None:
    assert exchange.EXCHANGE_PROTOCOL == 1
    assert exchange.VERBS == (
        ("hello", ("protocol",)),
        ("enroll", ("protocol",)),
        ("account", ("protocol", "identity", "account")),
        ("account-add", ("protocol", "identity", "account", "tool")),
        ("account-remove", ("protocol", "identity", "account")),
        ("signin", ("protocol", "identity", "account")),
        ("probe", ("protocol", "identity", "account")),
        ("stage", ("protocol", "identity", "token", "commit")),
        ("start", ("protocol", "identity", "token", "account")),
        ("state", ("protocol", "identity", "token")),
        ("result", ("protocol", "identity", "token")),
        ("stop", ("protocol", "identity", "token")),
        ("discard", ("protocol", "identity", "token")),
        ("progress", ("protocol", "identity", "token")),
    )
    assert exchange.INPUT_MEMBERS == ("brief.md", "input.pack", "launch.json", "inbox/<name>")
    assert exchange.RESULT_MEMBERS == ("report.md", "report.md.last.md", "stdout.tail", "stderr.tail", "result.bundle")
    assert {"exit", "stopped", "session", "hit", "ended", "artifacts"} == exchange.RESULT_KEYS
    assert {"size", "sha256"} == exchange.ARTIFACT_KEYS
