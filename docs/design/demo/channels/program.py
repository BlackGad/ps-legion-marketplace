from channels._contract import Channel

CHANNEL = Channel(
    id="program",
    name="My own program",
    color="orange1",
    summary="a program you run yourself on this computer",
    key_name="Key",
    key_question="Name of your program:",
    key_steps=[],
    code_hint="Put these two lines into the settings of {address} and start it:",
    try_hint="Send “Hello Post” from {place}.",
    legion_makes_key=True,
    demo_address="home-assistant",
    demo_sender="your program",
)
