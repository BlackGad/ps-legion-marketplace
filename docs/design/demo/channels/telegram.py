from channels._contract import Channel

CHANNEL = Channel(
    id="telegram",
    name="Telegram",
    color="deep_sky_blue1",
    summary="talk from your phone",
    key_name="Bot token",
    key_question="Do you already have a Telegram bot for Legion?",
    key_steps=[
        "In Telegram, open [bold]@BotFather[/] (Telegram's own bot for making bots).",
        "Send [bold]/newbot[/], then choose a name and a username.",
        "BotFather replies with a token, like [dim]123456:ABC-xyz...[/]\nCopy it. Don't send it to anyone.",
    ],
    code_hint="Open {address} in Telegram and send it this message:",
    try_hint="Write “Hello Post” in {place}.",
    topics=True,
    demo_address="@my_test_bot",
    demo_sender="You (@your_name)",
)
