from pathlib import Path

import pytest

from runwise.runbooks import RunbookIndex, parse_runbook
from tests.conftest import make_alert


def test_loads_all_shipped_runbooks(runbook_index: RunbookIndex) -> None:
    assert len(runbook_index) >= 7
    assert runbook_index.get("pod-crashlooping") is not None


def test_exact_alert_name_wins(runbook_index: RunbookIndex) -> None:
    matched = runbook_index.match(make_alert(alertname="KubePodCrashLooping"))
    assert matched[0].id == "pod-crashlooping"


def test_keywords_match_unknown_alert_names(runbook_index: RunbookIndex) -> None:
    alert = make_alert(alertname="CheckoutMemoryOOMKilled")
    assert runbook_index.match(alert)[0].id == "container-oomkilled"


def test_no_match_for_unrelated_alert(runbook_index: RunbookIndex) -> None:
    assert runbook_index.match(make_alert(alertname="Watchdog")) == []


def test_label_filter_excludes_and_boosts(tmp_path: Path) -> None:
    (tmp_path / "payments.md").write_text(
        "---\nid: payments-crash\ntitle: Payments crash\nalerts: [KubePodCrashLooping]\n"
        "labels: {team: payments}\n---\nbody\n"
    )
    (tmp_path / "generic.md").write_text(
        "---\nid: generic\ntitle: Generic\nalerts: [KubePodCrashLooping]\n---\nbody\n"
    )
    index = RunbookIndex.from_directory(tmp_path)
    payments = make_alert(alertname="KubePodCrashLooping", team="payments")
    other = make_alert(alertname="KubePodCrashLooping", team="search")
    assert [r.id for r in index.match(payments)] == ["payments-crash", "generic"]
    assert [r.id for r in index.match(other)] == ["generic"]


def test_bad_runbooks_are_skipped_not_fatal(tmp_path: Path) -> None:
    (tmp_path / "broken.md").write_text("no front matter here")
    (tmp_path / "ok.md").write_text("---\nid: ok\ntitle: OK\n---\nbody\n")
    assert len(RunbookIndex.from_directory(tmp_path)) == 1


def test_missing_directory_gives_empty_index(tmp_path: Path) -> None:
    assert len(RunbookIndex.from_directory(tmp_path / "nope")) == 0


def test_parse_requires_id_and_title(tmp_path: Path) -> None:
    path = tmp_path / "x.md"
    path.write_text("---\ntitle: no id\n---\nbody\n")
    with pytest.raises(ValueError, match="id"):
        parse_runbook(path)


def test_duplicate_ids_rejected(tmp_path: Path) -> None:
    for name in ("a.md", "b.md"):
        (tmp_path / name).write_text("---\nid: same\ntitle: T\n---\nbody\n")
    with pytest.raises(ValueError, match="duplicate"):
        RunbookIndex.from_directory(tmp_path)


def test_ref_builds_url(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("---\nid: a\ntitle: A\nalerts: [X]\n---\nbody\n")
    index = RunbookIndex.from_directory(tmp_path, base_url="https://git.example.com/runbooks/")
    ref = index.ref(index.match(make_alert(alertname="X"))[0], make_alert(alertname="X"))
    assert ref.url == "https://git.example.com/runbooks/a.md"
    assert ref.score == 1.0
