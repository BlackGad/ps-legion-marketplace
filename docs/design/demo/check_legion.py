"""Plays `legion` with scripted keys."""
import time

import replay
from replay import DOWN, ENTER, ESC, UP
from prompt_toolkit.data_structures import Size
from prompt_toolkit.output import DummyOutput

import legion
import look
import post
from sessions import FILE, Memory, Session


def play(name, keys, output=None):
    print(f"\n######## {name}")
    replay.play(lambda: legion.legion([], standalone_mode=False), keys, output)
    return Memory.load()


def duties(memory, name):
    return list(memory.guardians[name].duties)


FILE.unlink(missing_ok=True)
m = play("clean computer", ENTER + "river" + ENTER + "developer" + ENTER + ENTER + "fix login" + ENTER)
assert list(m.guardians) == ["river"] and duties(m, "river") == ["developer"] and m.sessions[0].work == "fix login" and m.sessions[0].account == "claude-a", m
Memory.sample().save()
m = play("continue: one step", DOWN + ENTER)
assert m.session("7c1e").account == "claude-a" and m.session("7c1e").ago == "just now" and len(m.sessions) == 3, m
m = play("empty account offers another", DOWN * 3 + ENTER + ENTER + ENTER)
new = m.sessions[-1]
assert len(m.sessions) == 4 and (new.came_from, new.account, new.guardian, new.work) == ("e94a", "claude-a", "river", "blog: search") and m.session("e94a").account == "claude-b", m
assert [item.id for item in m.recent()] == [new.id, "7c1e", "b20d"] and len(m.recent(True)) == 4, m
m = play("show the older one too and continue it", DOWN * 4 + ENTER + "p" + ESC + ENTER)                # "Show all 4 sessions" selects the first hidden one
assert m.session("e94a").pinned, m
Memory.sample().save()
m = play("move by hand", DOWN * 4 + ENTER + ENTER + ENTER)
assert m.session("7c1e").account == "claude-a" and (m.sessions[-1].came_from, m.sessions[-1].account, m.sessions[-1].work) == ("7c1e", "codex-a", "shop: payment page"), m
Memory.sample().save()
before = Memory.load()
assert play("Esc everywhere", ENTER + DOWN + ENTER + ESC + ESC + DOWN * 3 + ENTER + ESC + DOWN * 4 + ENTER + ENTER + ESC + ESC + ESC + ENTER) == before
m = play("empty account refused, new Guardian", ENTER + DOWN + DOWN + ENTER + "fern" + ENTER + ESC + ENTER + "news" + ENTER + DOWN + DOWN + ENTER + UP + ENTER + "write news" + ENTER)
assert duties(m, "fern") == ["news"] and m.sessions[-1].guardian == "fern" and m.sessions[-1].account == "codex-a", m
Memory.sample().save()
m = play("pin the last, it goes on top", DOWN * 3 + "p" + UP + UP + ENTER + ESC + ESC + ENTER)
assert [item.id for item in m.recent()] == ["e94a", "7c1e", "b20d"], m
m = play("unpin", DOWN + "p" + ESC + ENTER)
assert [item.id for item in m.recent()] == ["7c1e", "b20d", "e94a"], m
m = play("rename adds to the name; Esc keeps it", DOWN + "r" + " 2" + ENTER + "r" + "zzz" + ESC + ESC + ENTER)
assert m.session("7c1e").work == "shop: payment page 2", m
m = play("delete: Enter means no, Esc too, y deletes", DOWN * 2 + "x" + ENTER + "x" + ESC + "x" + "y" + ESC + ENTER)
assert [item.id for item in m.recent()] == ["7c1e", "e94a"], m
before = Memory.load()
assert play("letters do nothing elsewhere", "x" + "r" + "p" + UP + "x" + ESC + ENTER) == before
Memory.sample().save()
m = play("Guardian page: new duty", DOWN * 5 + ENTER * 2 + DOWN * 5 + ENTER + "tester" + ENTER + ESC * 3 + ENTER)
assert duties(m, "river") == ["developer", "tester"], m
Memory.sample().save()
before = Memory.load()
assert play("Channels, Limits, Status and back", DOWN * 6 + ENTER + UP + ENTER + DOWN + ENTER + DOWN + ENTER + DOWN + ENTER) == before
Memory.sample().save()
post.State.sample().save()
GUARDIANS = DOWN * 5 + ENTER
RIVER = GUARDIANS + ENTER  # name (selected), character, notes, remove, developer, + new duty, back
m = play("duty: Enter changes it, r too; the only duty stays", RIVER + DOWN * 4 + ENTER + "s" + ENTER + "r" + " and more" + ENTER + "x" + ESC * 3 + ENTER)
assert duties(m, "river") == ["developers and more"], m
m = play("duty: x deletes one of two", GUARDIANS + DOWN + ENTER + DOWN * 4 + "x" + "y" + ESC * 3 + ENTER)
assert duties(m, "stone") == ["release news"], m
m = play("character and notes", RIVER + DOWN + ENTER + "!" + ENTER + DOWN + ENTER + DOWN * 2 + ENTER + "Speak plainly." + ENTER + UP + "x" + "y" + UP + ENTER + " Yes." + ENTER + ESC * 4 + ENTER)
assert m.guardians["river"].character == "calm and brief!", m
assert m.guardians["river"].notes == ["Ask me before a merge. Yes.", "Speak plainly."], m
m = play("rename a Guardian: sessions and channels follow", GUARDIANS + "r" + "2" + ENTER + ESC * 2 + ENTER)
assert list(m.guardians) == ["river2", "stone"] and m.session("7c1e").guardian == "river2" and post.State.load().places[0].guardians == ["river2"], m
assert play("Esc again stays, Exit leaves without a question", ESC + ESC + ESC + "n" + UP + ENTER) == m
before = m
assert play("remove: Enter means no", GUARDIANS + "x" + ENTER + ESC * 2 + ENTER) == before
m = play("remove a Guardian", GUARDIANS + ENTER + DOWN * 3 + ENTER + "y" + ESC * 2 + ENTER)
assert list(m.guardians) == ["stone"] and all(item.guardian == "stone" for item in m.sessions) and post.State.load().places[0].purpose is None, m
# 20 sessions on a screen of 16 lines: the selected row and the keys line are always visible
m = Memory.sample()
m.sessions = [Session(f"{n:04x}", "river", "claude-a", "C:/", f"work {n}", time.time() - n * 60) for n in range(20)]
m.save()
seen, real = [], look.TableMenu.draw
def watch(menu):
    menu.drawn_at = menu.at  # a fast key can move the pointer before the drawing is reported
    if not menu.application.after_render._handlers[1:]:
        def after(app):
            info = menu.window.render_info
            line = list(menu.values)[menu.drawn_at]
            seen.append((menu.picked(), info.first_visible_line() <= line <= info.last_visible_line(), info.window_height))
        menu.application.after_render += after
    return real(menu)
look.TableMenu.draw = watch
class Small(DummyOutput):
    def get_size(self):
        return Size(rows=16, columns=100)
m = play("20 sessions on a small screen", DOWN * 9 + ENTER + DOWN * 10 + "p" + ESC + ENTER, Small())
look.TableMenu.draw = real
assert all(visible for _, visible, _ in seen) and {height for *_, height in seen} == {13}, seen
assert m.recent()[0].id == f"{18:04x}", m.recent()[0]
# connect a channel and link it, starting from the main screen
post.State().save()
Memory.sample().save()
play("Channels: connect", DOWN * 6 + ENTER + ENTER * 2 + "tok" + ENTER + "y" + ESC * 3 + ENTER)
s = post.State.load()
assert list(s.pairs) == ["@my_test_bot"] and len(s.places) == 1, s
print("ALL LEGION PLAYS PASSED")
