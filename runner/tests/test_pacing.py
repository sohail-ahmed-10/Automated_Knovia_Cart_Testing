from runner.pacing import Pacer


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_sends_up_to_the_limit_without_waiting():
    clock = FakeClock()
    pacer = Pacer(5, clock=clock, sleep=clock.sleep, margin_s=1.0)
    for _ in range(5):
        assert pacer.wait() == 0
        pacer.record_send()
        clock.now += 3  # an answer takes 3 s
    assert clock.slept == []


def test_the_next_send_waits_until_the_oldest_leaves_the_window():
    clock = FakeClock()
    pacer = Pacer(5, clock=clock, sleep=clock.sleep, margin_s=1.0)
    for _ in range(5):
        pacer.record_send()
        clock.now += 3
    # 5 sends at t=1000..1012, now t=1015: the first leaves the window at 1060 (+1 s margin).
    assert pacer.wait() == 46
    pacer.record_send()
    assert len(pacer.sent) == 5


def test_never_more_than_the_limit_in_any_60_s():
    clock = FakeClock()
    pacer = Pacer(5, clock=clock, sleep=clock.sleep, margin_s=0.5)
    sends = []
    for _ in range(30):
        pacer.wait()
        pacer.record_send()
        sends.append(clock.now)
        clock.now += 2
    for t in sends:
        assert sum(1 for s in sends if t <= s < t + 60) <= 5


def test_zero_turns_off_pacing():
    clock = FakeClock()
    pacer = Pacer(0, clock=clock, sleep=clock.sleep)
    for _ in range(20):
        assert pacer.wait() == 0
        pacer.record_send()


def test_slow_down_after_a_refusal():
    pacer = Pacer(3)
    assert pacer.slow_down() == 2
    assert pacer.slow_down() == 1
    assert pacer.slow_down() is None  # never below one line per minute
    assert Pacer(0).slow_down() is None  # pacing turned off stays off
