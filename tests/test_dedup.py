from runwise.dedup import TTLDeduper


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_suppresses_repeats_within_window() -> None:
    clock = FakeClock()
    d = TTLDeduper(60, clock=clock)
    assert d.should_process("a")
    assert not d.should_process("a")
    assert d.should_process("b")
    clock.now = 61
    assert d.should_process("a")


def test_forget_allows_immediate_retriage() -> None:
    d = TTLDeduper(60, clock=FakeClock())
    d.should_process("a")
    d.forget("a")
    assert d.should_process("a")


def test_zero_ttl_disables_dedup() -> None:
    d = TTLDeduper(0)
    assert d.should_process("a") and d.should_process("a")


def test_expired_entries_are_evicted() -> None:
    clock = FakeClock()
    d = TTLDeduper(10, clock=clock)
    for key in "abc":
        d.should_process(key)
    assert len(d) == 3
    clock.now = 11
    assert len(d) == 0
