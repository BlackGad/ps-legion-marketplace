from conftest import REPO


def test_post_and_its_host_have_no_provider_names() -> None:
    source = REPO / "plugins/legion/src/legion"
    paths = [*(source / "services/post").rglob("*.py"), *(source / "host").rglob("*.py")]
    assert paths
    assert [path.relative_to(source) for path in paths if "telegram" in path.read_text(encoding="utf-8").casefold()] == []
