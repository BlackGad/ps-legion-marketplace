"""Play the start, Guardian, chat and Inbox screens with invented data."""
import json
import re

import replay
from click.testing import CliRunner
from rich.cells import cell_len

import legion
import look
import post
from replay import ENTER, ESC
from sessions import Memory


def root():
    legion.legion([], standalone_mode=False)


def data():
    Memory.sample().save()
    post.State.sample().save()


def sessions(output, pictures):
    Memory().save()
    post.State().save()
    replay.play(root, [
        ("Start", "@new"), "river" + ENTER, "developer" + ENTER, "@claude-a",
        ("First session in chat", "read shop" + ENTER), "fix login" + ENTER, "n",
        ESC, ESC, ENTER,
    ], output, pictures)
    memory = Memory.load()
    assert list(memory.guardians) == ["river"] and memory.sessions[0].work == "fix login"
    assert memory.sessions[0].declined == ["shop"] and memory.sessions[0].latest.account == "claude-a"
    data()
    replay.play(root, [
        ("Populated start", "%p = e94a"), "%r = 7c1e", " 2" + ENTER,
        "%x = b20d", ENTER, "%x = b20d", "y",
        "@= 7c1e", ESC,
        "@= e94a", ("Empty account", "@move"), "@claude-a", ("Continue from the handoff", ESC),
        "%p = e94a", ESC, "n", "@back",
    ], output, pictures)
    memory = Memory.load()
    assert not memory.session("b20d") and not memory.session("e94a").pinned
    assert memory.session("7c1e").work == "shop: payment page 2"
    assert len(memory.sessions) == 2
    assert [chat.account for chat in memory.session("e94a").conversations] == ["claude-a", "claude-b"]
    result = CliRunner().invoke(legion.legion, ["--continue", "7c1e"])
    assert result.exit_code == 0 and "7c1e: river continues" in result.output

    data()
    replay.play(root, [
        "@continue-account", ("Choose a session", "@= 7c1e"), ESC, ESC,
        ENTER, ("Choose the session again", ENTER), "@codex-a", ESC, "@back",
    ], output, pictures)
    assert Memory.load().session("7c1e").latest.account == "codex-a"

    Memory(accounts_ready=False).save()
    replay.play(root, ["@new", "fern" + ENTER, "editor" + ENTER,
                       ("No accounts", ENTER), "@back"], output, pictures)
    assert list(Memory.load().guardians) == ["fern"] and not Memory.load().sessions

    data()
    run = CliRunner().invoke

    def mcp(*args):
        result = run(legion.legion, ["mcp", "overseer", *args])
        return json.loads(result.output)

    items = mcp()["data"]["sessions"]
    assert all("call_id" not in item for item in items)
    started = mcp("--guardian", "river", "--chat", "first")["data"]["session"]
    short, call = started["id"], started["call_id"]
    assert re.fullmatch(r"[0-9a-f]{4}-[0-9a-f]{6}", call) and call.startswith(short + "-")
    assert not mcp("--session", call, "--chat", "other")["ok"]
    assert mcp("--session", call, "--chat", "first", "--title", "shop checkout",
               "--handoff", "Check the test report.")["data"]["session"]["title"] == "shop checkout"
    reopened = mcp("--session", short, "--chat", "first")["data"]["session"]
    assert reopened["id"] == short and reopened["call_id"] != call
    assert mcp("--session", reopened["call_id"], "--chat", "first")["data"]["session"] == reopened
    assert mcp("--session", call, "--chat", "first")["ok"]
    another = mcp("--session", short, "--chat", "other")["data"]
    assert another["session"]["id"] == short and another["session"]["call_id"] != call
    assert another["context"]["handoff"] == "Check the test report."
    assert not mcp("--session", short, "--title", "wrong")["ok"]
    assert run(legion.legion, ["session", "rename", short, "shop"]).exit_code == 0
    assert Memory.load().session(short).work == "shop"
    assert run(legion.legion, ["sample", "--many"]).exit_code == 0
    memory = Memory.load()
    last = memory.recent()[-1].id
    replay.play(root, ["@all", f"%p = {last}", ESC, ENTER], replay.Window(output.size.columns, rows=16))
    assert Memory.load().recent()[0].id == last


def guardians(output, pictures):
    data()
    replay.play(root, [
        "@guardians", ("Guardians", "@= river"), ("Guardian settings", "@character"),
        "!" + ENTER, "@notes", ("Guardian notes", "@new"), "Speak plainly." + ENTER, ESC,
        "@add-duty", "tester" + ENTER, "%r duty tester", "s" + ENTER,
        "%x duty testers", "y", ESC, "%r = river", "2" + ENTER, "%x = river2", ENTER, ESC,
        "@guardians", "%x = river2", "y", ESC, "@back",
    ], output, pictures)
    memory = Memory.load()
    assert "river2" not in memory.guardians and all(item.guardian != "river2" for item in memory.sessions)
    state = post.State.load()
    assert state.places[0].purpose is None and state.open_letters()[0].guardian == "river2"


def chat(output, pictures):
    data()
    memory = Memory.load()
    notes = ["Use the shop vocabulary in status updates.", "Ask before publishing owner-facing changes.",
             "Keep the summary short and put the decision first."]
    memory.guardians["river"].notes = [*notes, notes[0]]
    memory.save()
    replay.play(root, [
        "@chat", ("Open chat", "start overseer" + ENTER), ("Overseer choice", "@guardian river"),
        ("Attached chat", "rename session shop notes" + ENTER),
        "read blog" + ENTER, "fix login in blog" + ENTER, ("Seal offer", "n"),
        "fix search in blog" + ENTER, "fix login in shop" + ENTER, "y", "check mail in blog" + ENTER,
        ("Repository letter question", "@leave open"),
        "check mail in blog" + ENTER, "remember " + notes[1] + ENTER, ("Compaction decline", "n"),
        ("Conversation after decline", ESC), "@chat", "start overseer stone" + ENTER,
        "check mail in blog" + ENTER, ESC, "@chat", "start overseer fern" + ENTER,
        "check mail in blog" + ENTER, ESC, "@back",
    ], output, pictures)
    memory = Memory.load()
    river, stone, fern = memory.sessions[-3:]
    assert river.work == "shop notes" and river.declined == ["blog"] and memory.sealed == ["shop"]
    assert memory.compaction_declined["river"] and not memory.note_backups
    letter = next(item for item in post.State.load().letters if item.id == "101c")
    assert letter.asked and letter.handled
    assert any("already asked" in line for line in stone.conversation)
    assert f"fern: Settled letter {letter.id}." in fern.conversation
    assert sum("without blog" in line for line in river.conversation) == 1

    memory.guardians["river"].notes += ["Keep questions next to the decision they change."] * 4
    memory.save()
    replay.play(root, [
        "@chat", "start overseer river" + ENTER, "remember " + notes[2] + ENTER,
        ("Compaction proposal", "y"), ("Compaction accepted", ESC), "@back",
    ], output, pictures)
    memory = Memory.load()
    assert memory.note_backups["river"] and memory.guardians["river"].notes == [
        *notes, "Keep questions next to the decision they change."
    ]


def delegation(output, pictures):
    data()
    state = post.State.load()
    state.letters = [post.Letter("101c", "Proofread the welcome page.", "owner", repo="blog")]
    state.save()
    replay.play(root, [
        "@chat", "start overseer river" + ENTER, "check mail in blog" + ENTER,
        "@delegate", ("Pick a delegate", "@fern"), ("Delegate approval", "y"), ESC,
        "@inbox", "@101c", "@give", "@stone", "y", ESC,
        "@chat", "start overseer fern" + ENTER, "check mail" + ENTER, ESC,
        "@chat", "start overseer stone" + ENTER, "check mail" + ENTER,
        ("Delegated result in chat", ESC), "@back",
    ], output, pictures)
    first, request, result = post.State.load().letters
    assert request.guardian == "fern" and result.guardian == first.guardian == "stone"
    assert request.first == result.first == first.id and result.result
    assert first.handled and request.handled and result.handled

    memory = Memory.load()
    delegate = next(session for session in memory.sessions if session.guardian == "fern")
    requester = memory.session(request.reply_session)
    assert requester and requester.guardian == "river" and result.reply_session == requester.id
    request.handled = False
    state.letters = [first, request]
    state.save()
    legion.chat_mail(memory, delegate, state, "blog")
    first, request, result = post.State.load().letters
    assert first.handled and request.handled and not result.handled
    assert result.result and not result.first and result.guardian == "river" and result.reply_session == requester.id


def mail_and_output(output, pictures):
    data()
    replay.play(root, [
        "@inbox", ("Inbox", "@101b"), ("Letter conversation", "@give"),
        ("Inbox recipient", "@fern"), ("Move both letters", "n"), "@101a", "@give", "@fern", "y",
        "@101f", "@remove", ("Remove a letter", "y"), ESC, "@status", ENTER, "@limits", ENTER, "@back",
    ], output, pictures)
    state = post.State.load()
    first, result, _, _, _, gone = state.letters
    assert first.guardian == result.guardian == "fern" and first.first_address == "river · shop"
    assert all(item.level == "Information" and not item.source for item in (first, result))
    assert gone.handled and first.id in [letter.id for letter in state.open_letters()]
    run = CliRunner().invoke
    for command, word in ((["session", "list"], "7c1e"), (["guardian", "list"], "river"),
                          (["inbox", "list"], "101a"),
                          (["status"], "Service"), (["limits"], "codex-a")):
        wide = run(legion.legion, [*command, "--no-color", "--width", "120"])
        narrow = run(legion.legion, [*command, "--width", "28"])
        view = run(legion.legion, [*command, "--json", "--width", "16", "--no-color"])
        assert wide.exit_code == narrow.exit_code == view.exit_code == 0, (wide.exception, narrow.exception, view.exception, wide.output, narrow.output, view.output)
        assert word in wide.output and word in narrow.output and "\x1b" not in narrow.output
        if command == ["inbox", "list"]:
            assert "Session" not in wide.output
        assert max(map(cell_len, narrow.output.splitlines())) <= 28, narrow.output
        assert json.loads(view.output)["ok"] and "call_id" not in view.output
        if pictures is not None:
            rendered = run(legion.legion, [*command, "--no-color", "--width", str(output.size.columns)])
            pictures["Plain " + " ".join(command)] = rendered.output.strip()


if __name__ == "__main__":
    replay.run_plays({"sessions": sessions, "guardians": guardians, "chat": chat, "delegation": delegation, "mail-output": mail_and_output})
