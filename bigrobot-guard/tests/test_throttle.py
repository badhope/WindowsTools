"""拟人发送节流单测。"""
from bigrobot_guard_core.throttle import GroupThrottle, send_delay


def test_send_delay_scales_and_caps():
    short = send_delay(10, False, rng=lambda: 0.5)
    long = send_delay(400, False, rng=lambda: 0.5)
    assert long > short
    assert send_delay(100000, True, rng=lambda: 1.0) <= 22.0
    assert send_delay(5, True, rng=lambda: 0.5) >= send_delay(5, False, rng=lambda: 0.5)
    assert send_delay(5, False, rng=lambda: 0.0) >= 0.8


def test_throttle_gap_randomized():
    now = [100.0]
    th = GroupThrottle(min_gap=10, hourly_cap=100, now=lambda: now[0])
    assert th.wait_seconds("g") == 0.0
    th.record("g")
    now[0] = 105.0
    w = th.wait_seconds("g")
    assert 3.0 <= w <= 9.0
    now[0] = 112.0
    assert th.wait_seconds("g") == 0.0


def test_throttle_hourly_cap():
    now = [0.0]
    th = GroupThrottle(min_gap=0, hourly_cap=2, now=lambda: now[0])
    th.record("g")
    th.record("g")
    assert th.wait_seconds("g") == -1.0
    now[0] = 3601.0
    assert th.wait_seconds("g") == 0.0


def test_throttle_per_chat_isolated():
    th = GroupThrottle(min_gap=0, hourly_cap=1, now=lambda: 0.0)
    th.record("a")
    assert th.wait_seconds("a") == -1.0
    assert th.wait_seconds("b") == 0.0


def test_throttle_zero_cap_means_unlimited():
    now = [0.0]
    th = GroupThrottle(min_gap=0, hourly_cap=0, now=lambda: now[0])
    for _ in range(100):
        th.record("g")
    assert th.wait_seconds("g") == 0.0


def test_throttle_reset_clears_counters():
    now = [0.0]
    th = GroupThrottle(min_gap=0, hourly_cap=1, now=lambda: now[0])
    th.record("g")
    assert th.wait_seconds("g") == -1.0
    th.reset()
    assert th.wait_seconds("g") == 0.0