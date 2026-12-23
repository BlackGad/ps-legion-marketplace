from channels._contract import Channel

CHANNEL = Channel(
    id="telegram",
    name="Telegram",
    summary="talk from your phone",
    key_name="Bot token",
    key_question="Do you already have a Telegram bot for Legion?",
    key_steps=[
        "In the real flow, Telegram issues the token for a new bot.",
        "For this demo, enter any invented text.",
    ],
    code_hint="Open {address} in Telegram and send it this message:",
    topics=True,
    demo_address="@my_test_bot",
    demo_sender="the demo owner",
)
