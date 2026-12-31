"""Play the Channels screens and plain Post commands with invented data."""
from dataclasses import replace

import replay
from click.testing import CliRunner

import post
from replay import ENTER, ESC
from sessions import Memory
from state import OldIds, State

BOT, PROGRAM = "@my_test_bot", "fern.example"
SHOP, BLOG = r"X:\demo\shop", r"X:\demo\blog"


def topics(output, pictures):
    Memory.sample().save()
    State().save()
    replay.play(post.menu, [
        ("Choose channel type", "@telegram"), "@yes", "invented" + ENTER, ("Pair bot", "y"),
        ("Topic purpose", "@talk"), "@= river",
        ("Talk settings", "@repo"), SHOP + r"\src" + ENTER, ("Resolve a repository", "y"),
        "@orders", ("Orders warning", "Yes" + ENTER), "@orders", "yes" + ENTER,
        "@test", ("Incoming message", "@fresh"), ("Order received", ENTER),
        "@repo", "\x15" + BLOG + ENTER, "@test", "@reply", ("Stale reply", ENTER),
        "@test", "@fresh", ("Owner’s word received", ENTER), ESC, ESC,
    ], output, pictures)
    state = State.load()
    place = state.places[0]
    assert place.repos == [BLOG] and not place.orders and place.revision > 1
    assert [letter.level for letter in state.letters] == ["Information", "Owner's word"]
    assert len(state.letters) == 2
    replay.play(post.menu, [
        f"@topic {BOT}", "shop" + ENTER, "@follow", SHOP + ENTER,
        ("Follow settings", "@send"), "releases" + ENTER,
        "@name", " news" + ENTER, ESC,
        f"@channel {BOT}", "@single", "@mail", BLOG + ENTER, ("Replace all topics", "y"),
        ("Leave messages settings", "@test"), "@fresh", ENTER, ESC, ESC, ESC,
    ], output, pictures)
    state = State.load()
    assert len(state.places) == 1 and state.places[0].purpose == "mail"
    assert state.letters[-1].level == "Information" and state.letters[-1].repo == "blog"


def keys(output, pictures):
    Memory.sample().save()
    State.sample().save()
    replay.play(post.menu, [
        ("Channels", f"@channel {PROGRAM}"), ("Program channel", "@key"),
        ("Change key reason", "@routine"), ("New program key", ENTER),
        ("Two working keys", "@connect"), ("New key in use", "@key"), "@routine", ENTER,
        "@expire", "@key", "@routine", ENTER, "@stop", ("Stop old key confirmation", "y"),
        ("Old key stopped", "@connect"), ESC,
        "@place c003", "@orders", "yes" + ENTER, "@test", "@fresh", ENTER, ESC,
        f"@channel {PROGRAM}", "@key", "@lost", ("Lost key confirmation", "y"),
        ("Replacement after loss", ENTER), "@connect", ESC,
        f"@channel {BOT}", ("Bot channel", "@~failed"), ("Failed deliveries", ENTER),
        "@key", "@routine", ("Bot token entry", "invented" + ENTER),
        ("Same bot proof", "n"), ("Wrong bot refused", ENTER),
        "@key", "@lost", "y", "invented" + ENTER, "y", ("Bot token replaced", ENTER), ESC, ESC,
    ], output, pictures)
    state = State.load()
    assert state.changing_keys == {PROGRAM: "active", BOT: "active"}
    assert not state.find(PROGRAM, None).orders and not state.find(BOT, "reviews").orders
    assert state.letters[-1].level == "Information"
    assert "invented" not in post.FILE.read_text(encoding="utf-8")


def program_and_routing(output, pictures):
    Memory.sample().save()
    State.sample().save()
    replay.play(post.menu, [
        "@new-channel", "@program", ENTER, ("Program abilities", "@continue"),
        ("Program pairing proof", "y"), "@talk", "@= stone", ESC,
        "@channel stone.example", "@abilities", "@continue", ESC,
        ("Test routing", "@try"), "@= river", SHOP + ENTER, ("Routing conditions", "@continue"), ENTER, ESC,
    ], output, pictures)
    state = State.load()
    assert state.channel("stone.example").incoming
    current = state.version("river", SHOP)
    assert state.choices("river", SHOP) == {"4f1c": "releases and anything that is broken"}
    assert [place.topic for place in state.route("river", SHOP, ["4f1c"], current)] == [None, "shop"]
    assert [place.topic for place in state.route("river", SHOP, [], current)] == [None]
    state.replace(replace(state.places[1], repos=[BLOG]))
    for ids, version in (([], current), (["4f1c"], state.version("river", SHOP))):
        try:
            state.route("river", SHOP, ids, version)
        except OldIds:
            continue
        raise AssertionError("Stale topic list or ID was accepted")


def scripts(output, pictures):
    Memory.sample().save()
    State.sample().save()
    run = CliRunner().invoke
    result = run(post.post, ["pair", "telegram"])
    assert result.exit_code and "Pair in legion" in result.output
    args = ["use", BOT, "--topic", "blog", "--for", "follow", "--repo", BLOG]
    assert run(post.post, args).exit_code == 0
    state = State.load()
    place = state.find(BOT, "blog")
    assert place.id in state.prepared and place.purpose is None
    assert run(post.post, args).exit_code == 0 and State.load() == state
    replay.play(post.menu, [
        f"@place {place.id}", "n", f"@place {place.id}", "y", ESC, ESC,
    ], output, pictures)
    assert State.load().find(BOT, "blog").purpose == "follow"
    assert run(post.post, ["rename", BOT, "blog", "news"]).exit_code == 0
    assert run(post.post, ["remove", BOT, "news"]).exit_code == 0
    assert run(post.post, ["revoke-orders", BOT, "--topic", "reviews"]).exit_code == 0
    assert not State.load().find(BOT, "reviews").orders
    assert run(post.post, ["unpair", PROGRAM]).exit_code == 0
    assert PROGRAM not in State.load().pairs


if __name__ == "__main__":
    replay.run_plays({"topics": topics, "keys": keys, "routing": program_and_routing, "scripts": scripts})
