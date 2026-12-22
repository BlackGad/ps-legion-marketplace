from channels._contract import Channel

CHANNEL = Channel(
    id="alerts",
    name="Build alerts",
    color="orange1",
    summary="invented channel: only brings messages in, no topics",
    key_name="Server key",
    key_question="Do you already have a key from your build server?",
    key_steps=[
        "Open your build server's settings and find [bold]Notifications[/].",
        "Create a key named [bold]Legion[/] and copy it.",
    ],
    code_hint="In {address}, press “Send test alert” and enter this code:",
    try_hint="Press “Send test alert” in {place}.",
    outgoing=False,
    orders=False,
    demo_address="build.example",
    demo_sender="Build server at build.example",
)
