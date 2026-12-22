"""Plays the Channels screens of `legion` with scripted keys."""
import os
from pathlib import Path

import replay
from replay import DOWN, ENTER, ESC, UP
import post
from sessions import Memory
from state import OldIds, State


def play(keys):
    replay.play(post.menu, keys)
    return State.load()


def script(*args):
    post.post(list(args), standalone_mode=False)
    return State.load()


Memory.sample().save()
HOME = Path(os.environ["LEGION_DEMO_HOME"]).resolve()
SHOP, BLOG, DOCS = (str(HOME / name) for name in ("shop", "blog", "docs"))
for repo in (SHOP, BLOG, DOCS):
    Path(repo).mkdir()
MAIN, NEWS = DOWN + ENTER, DOWN * 2 + ENTER  # from the list of channels to the channel itself, and to its topic
# lines of a page: [name], purpose, guardian, repository, [what to send, or orders], test, [remove], back; the pointer stays on the changed line
s = play(ENTER * 2 + "tok" + ENTER + "y" + ENTER * 2          # connect, talk with river
         + DOWN * 2 + ENTER + SHOP + ENTER                      # about shop
         + DOWN + ENTER + "yes" + ENTER + ESC * 2)            # orders
main = s.places[0]
assert (main.purpose, main.guardians, main.repos, main.orders) == ("talk", ["river"], [SHOP], True), s
s = play(NEWS + "news" + ENTER + DOWN + ENTER + ENTER + DOWN * 4 + ENTER + "releases" + ENTER + ESC * 2)
news = s.places[1]
assert (news.topic, news.purpose, news.repos, news.send) == ("news", "follow", [], "releases") and news.send_id, s
s = play(NEWS + DOWN * 4 + ENTER + " only" + ENTER + ENTER + ENTER + ESC * 2)                   # new text: new id; the same text keeps it
assert s.places[1].send == "releases only" and s.places[1].send_id != news.send_id, s
assert play(NEWS + DOWN * 4 + ENTER * 2 + ESC * 2) == s
s = play(NEWS + ENTER + " 2" + ENTER + ESC * 2)
assert s.places[1].topic == "news 2", s                                                       # another name
s = play(NEWS + DOWN * 3 + ENTER + "shop" + ENTER + "\x7f" * 4 + DOCS + ENTER + ENTER + UP + ENTER + SHOP + ENTER + ENTER + ESC * 2)   # "shop" alone is refused
assert s.places[1].repos == [DOCS, SHOP], s                                               # several repositories
assert play(NEWS + DOWN * 3 + ENTER + UP * 2 + ENTER + DOWN * 2 + ENTER + ESC * 2).places[1].repos == [DOCS]   # unticked
assert play(MAIN + DOWN * 3 + ENTER + ESC * 2).places[0].orders is False                      # orders off needs no question
assert play(MAIN + DOWN * 3 + ENTER + "no" + ENTER + ESC * 2).places[0].orders is False
play(MAIN + DOWN * 3 + ENTER + "yes" + ENTER + ESC * 2)
s = play(MAIN + DOWN + ENTER + DOWN + ENTER + ESC * 2)
assert s.places[0].guardians == ["stone"] and not s.places[0].orders, s                       # another Guardian: orders are gone
s = play(MAIN + ENTER + DOWN * 2 + ENTER + BLOG + ENTER + ESC * 2)
assert (s.places[0].purpose, s.places[0].guardians, s.places[0].repos) == ("mail", [], [BLOG]), s
before = s
assert play(MAIN + DOWN * 2 + ENTER + ESC * 2) == before                                      # a test message
assert play(MAIN + ENTER + ENTER + ESC * 4) == before                                         # Esc in the questions
kept = State.load()
s = play(UP * 3 + ENTER + DOWN + ENTER * 3 + "y" + ENTER * 2 + DOWN * 4 + ENTER + ESC * 2)            # my own program: name, abilities, key, yes, talk with river, a test message
own = s.of("home-assistant")
assert s.pairs["home-assistant"] == "program" and (own[0].purpose, own[0].guardians, own[0].orders) == ("talk", ["river"], False), s
assert s.abilities["home-assistant"] == ["incoming", "outgoing"] and not s.channel("home-assistant").topics, s
OWN = UP * 5 + ENTER + ENTER                                                                       # its page, change what it can do
s = play(OWN + UP * 3 + ENTER + DOWN + ENTER + DOWN * 2 + ENTER                                    # neither in nor out is refused
         + UP * 2 + ENTER + DOWN + ENTER + DOWN + ENTER + ESC)                                     # only receives, with topics
assert s.abilities["home-assistant"] == ["outgoing", "topics"] and s.of("home-assistant")[0].purpose is None, s
assert play(UP * 6 + ENTER + DOWN + ENTER + "y" + ESC) == s                                           # a new key changes nothing else
assert play(UP * 6 + ENTER + DOWN + ENTER + ENTER + ESC) == s                                         # Enter means no
s = play(UP * 5 + ENTER * 3 + ESC * 2)                                                             # now it can only follow the work
assert s.of("home-assistant")[0].purpose == "follow", s
kept.save()
assert play(UP * 3 + ENTER + DOWN + ENTER * 3 + "n" + ESC * 4) == kept                               # not my program: nothing is connected
s = play(UP * 3 + ENTER + DOWN * 2 + ENTER + DOWN + ENTER + "k" + ENTER + "y" + ENTER * 2 + ESC * 2)   # a channel that only brings messages in
assert s.of("build.example")[0].purpose == "talk" and s.of("build.example")[0].guardians == ["river"], s
before = State.load()
ONE = DOWN + UP + ENTER * 2                                                                     # the first channel, use it for one thing
assert play(ONE + UP * 2 + ENTER * 2 + ENTER + ESC * 2) == before                                        # Enter means no, Esc goes back
s = play(ONE + UP * 2 + ENTER * 2 + "y" + ESC * 2)
only = s.of("@my_test_bot")
assert len(only) == 1 and (only[0].topic, only[0].purpose, only[0].guardians) == (None, "talk", ["river"]), s
assert len(s.places) == 2, s                                                                    # the other channel is untouched
before.save()
s = play(DOWN * 4 + ENTER + ENTER + "y" + ESC)
assert list(s.pairs) == ["@my_test_bot"] and len(s.places) == 2, s
s = play(NEWS + UP * 2 + ENTER + "y" + ESC)
assert len(s.places) == 1, s

# who gets a message
s = State.sample(); s.places[1].repos = [SHOP]; s.save()
topics = lambda *message: [place.topic for place in s.route(*message)]
assert s.choices("river", SHOP) == {"4f1c": "releases and anything that is broken"} and not s.choices("river", BLOG) and not s.choices("river", None)
assert topics("river", SHOP, ["4f1c"]) == [None, "shop"]
assert topics("river", SHOP, []) == [None]                                                     # it did not fit
assert topics("stone", SHOP.upper() if os.name == "nt" else SHOP, ["4f1c"]) == ["shop", "reviews"]
for ids, repo in ((["dead"], SHOP), (["4f1c"], BLOG), (["4f1c", "dead"], SHOP)):              # old, not allowed here, one of two
    try:
        s.route("river", repo, ids)
    except OldIds:
        continue
    raise AssertionError(ids)
TRY = UP * 2 + ENTER + DOWN + ENTER                                                             # as river
play(TRY + SHOP + ENTER + UP * 2 + ENTER + DOWN * 2 + ENTER + ESC)
play(TRY + ENTER + ESC)                                                                         # no repository: nothing to choose

# a script prepares, a person allows
s = script("use", "@my_test_bot", "--topic", "blog", "--for", "follow", "--repo", BLOG)
assert s.places[-1].waiting and "blog" not in [place.topic for place in s.route("stone", BLOG, [])], s
assert script("use", "@my_test_bot", "--topic", "blog", "--for", "follow", "--repo", BLOG) == s
s = play(DOWN * 4 + ENTER + DOWN * 5 + ENTER + ESC * 2)
assert not s.places[-1].waiting and "blog" in [place.topic for place in s.route("stone", BLOG, [])], s
s = script("rename", "@my_test_bot", "blog", "news")
assert s.places[-1].topic == "news"
s = script("remove", "@my_test_bot", "news")
assert len(s.places) == 4
print("ALL SCRIPTED PLAYS PASSED")
