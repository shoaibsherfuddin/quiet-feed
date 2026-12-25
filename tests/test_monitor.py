"""What the monitor may conclude from which evidence. All times are seconds on a simulated clock."""

import pytest

from quiet_feed.monitor import Monitor, Status

MINUTE = 60
S = "vpn"


class Feed:
    """A source with a heartbeat on every minute and an event half a minute later."""

    def __init__(self):
        self.monitor = Monitor()
        self.made = 0

    def run(self, start, end, *, events=True, arrive=True, delay=1, beats=True, readable=True):
        for minute in range(start, end):
            at = minute * MINUTE
            if beats:
                self.monitor.heartbeat(S, at, self.made)
            if events:
                self.made += 1
                if arrive and readable:
                    self.monitor.event(S, f"m{minute}", at + 30, at + 30 + delay)
                elif arrive:
                    self.monitor.unreadable(S, at + 30 + delay)
        return self

    def at(self, minute):
        return self.monitor.verdict(S, minute * MINUTE)


def test_a_feed_that_works_is_healthy():
    assert Feed().run(0, 60).at(60).status is Status.HEALTHY


def test_silence_with_a_steady_count_is_quiet():
    verdict = Feed().run(0, 30).run(30, 60, events=False).at(60)
    assert verdict.status is Status.QUIET
    assert "made no events" in verdict.reason


def test_silence_without_heartbeats_is_unknown_however_long_it_lasts():
    for minute in (35, 60, 600):
        verdict = Feed().run(0, 30).at(minute)
        assert verdict.status is Status.UNKNOWN
        assert "neither events nor heartbeats" in verdict.reason


def test_missing_events_are_first_unknown_and_lost_only_after_the_deadline():
    def after(minute):
        return Feed().run(0, 30).run(30, minute, arrive=False).at(minute)

    assert after(32).status is Status.HEALTHY  # within the normal delay
    early = after(45)
    assert early.status is Status.UNKNOWN
    assert "late or lost" in early.reason
    assert after(70).status is Status.DROPPED


def test_newer_events_that_got_through_prove_the_loss_earlier():
    feed = Feed().run(0, 30).run(30, 36, arrive=False).run(36, 45)
    verdict = feed.at(45)
    assert verdict.status is Status.DROPPED
    assert verdict.missing == 6


def test_events_that_arrive_late_are_delayed_not_lost():
    feed = Feed().run(0, 30)
    for minute in range(30, 40):
        feed.monitor.heartbeat(S, minute * MINUTE, 30 + minute - 30)
    for minute in range(30, 40):
        feed.monitor.event(S, f"late{minute}", minute * MINUTE + 30, 41 * MINUTE)
    feed.monitor.heartbeat(S, 40 * MINUTE, 40)
    feed.monitor.heartbeat(S, 41 * MINUTE, 40)
    verdict = feed.at(41)
    assert verdict.status is Status.DELAYED
    assert verdict.missing == 0


def test_overtaken_events_are_not_lost_while_late_ones_still_come_in():
    """A delay of 12 minutes ends: new events come at once, old ones are still on the way."""

    def feed(until):
        feed = Feed().run(0, 30)
        for minute in range(30, until):
            delay = 12 * MINUTE if minute < 45 else 1
            feed.monitor.heartbeat(S, minute * MINUTE, minute)
            if minute * MINUTE + 30 + delay <= until * MINUTE:
                feed.monitor.event(
                    S, f"m{minute}", minute * MINUTE + 30, minute * MINUTE + 30 + delay
                )
        return feed

    for until in (48, 52, 56):
        verdict = feed(until).at(until)
        assert verdict.status is Status.DELAYED, until
    assert feed(75).at(75).status is Status.HEALTHY


def test_unreadable_events_are_neither_missing_nor_fine():
    verdict = Feed().run(0, 30).run(30, 60, readable=False).at(60)
    assert verdict.status is Status.MALFORMED
    assert verdict.missing == 0


def test_a_single_bad_line_is_not_an_alarm():
    feed = Feed().run(0, 60)
    feed.monitor.unreadable(S, 59 * MINUTE)
    assert feed.at(60).status is Status.HEALTHY


def test_events_without_heartbeats_cannot_be_called_complete():
    verdict = Feed().run(0, 30).run(30, 60, beats=False).at(60)
    assert verdict.status is Status.UNKNOWN
    assert "cannot be checked" in verdict.reason


def test_duplicates_do_not_hide_a_loss():
    feed = Feed().run(0, 30)
    for minute in range(30, 40):
        feed.monitor.heartbeat(S, minute * MINUTE, 30 + minute - 30)
        # The same event is delivered again and again, the others are lost.
        feed.monitor.event(S, "m30", 30 * MINUTE + 30, minute * MINUTE + 31)
    feed.made = 40
    feed.run(41, 46)
    assert feed.at(46).status is Status.DROPPED


def test_a_restart_resets_the_count_and_is_not_a_loss():
    feed = Feed().run(0, 30)
    feed.made = 0
    feed.run(30, 60)
    verdict = feed.at(60)
    assert verdict.status is Status.HEALTHY
    assert verdict.missing == 0


def test_a_lost_heartbeat_only_makes_the_interval_longer():
    feed = Feed().run(0, 30).run(30, 32, beats=False).run(32, 40)
    assert feed.at(40).status is Status.HEALTHY


def test_heartbeats_out_of_order_give_the_same_answer():
    beats = [(m * MINUTE, m) for m in range(20)]
    verdicts = []
    for order in (beats, beats[::-1]):
        monitor = Monitor()
        for at, count in order:
            monitor.heartbeat(S, at, count, arrived=19 * MINUTE)
        verdicts.append(monitor.verdict(S, 20 * MINUTE))
    assert verdicts[0] == verdicts[1]


def test_nothing_from_the_future_is_used():
    feed = Feed().run(0, 60)
    with pytest.raises(ValueError, match="past"):
        feed.at(30)


def test_a_source_never_heard_of_is_unknown():
    assert Monitor().verdict("new", 0).status is Status.UNKNOWN


def test_a_wrong_clock_does_not_look_like_a_loss():
    """Counts are compared on the source's own clock, so only the delay looks strange."""
    monitor = Monitor()
    for minute in range(60):
        at = minute * MINUTE
        monitor.heartbeat(S, at - 600, minute, arrived=at)
        monitor.event(S, f"e{minute}", at + 30 - 600, at + 31)
    verdict = monitor.verdict(S, 60 * MINUTE)
    assert verdict.missing == 0
    assert verdict.status is Status.DELAYED


def busy(minutes, arrives, clock=0.0):
    """Ten events a minute. `arrives(minute, n)` is the delay in seconds, or None for a loss."""
    monitor = Monitor()
    for minute in range(minutes + 1):
        at = minute * MINUTE
        monitor.heartbeat(S, at + clock, 10 * minute, arrived=at)
        for n in range(10):
            delay = arrives(minute, n)
            if delay is not None and at + 5 * n + 1 + delay <= minutes * MINUTE:
                monitor.event(S, f"{minute}.{n}", at + 5 * n + 1 + clock, at + 5 * n + 1 + delay)
    return monitor.verdict(S, minutes * MINUTE)


def test_a_normal_delay_on_a_busy_source_is_healthy():
    verdict = busy(60, lambda minute, n: 90)
    assert (verdict.status, verdict.missing) == (Status.HEALTHY, 0)


def test_a_few_late_events_among_many_new_ones_still_mean_delayed():
    def arrives(minute, n):
        if minute not in (30, 31, 32):
            return 1
        return 7 * MINUTE if n == 0 else 60 * MINUTE

    verdict = busy(40, arrives)
    assert verdict.status is Status.DELAYED
    assert verdict.missing == 27


def test_a_loss_is_seen_even_if_the_clock_of_the_source_is_an_hour_behind():
    verdict = busy(60, lambda minute, n: 1 if minute < 30 else None, clock=-3600)
    assert verdict.missing > 200
    assert verdict.status.alarm


def test_a_source_that_restarts_and_does_nothing_is_quiet():
    feed = Feed().run(0, 30).run(30, 55, events=False)
    feed.made = 0
    assert feed.run(55, 60, events=False).at(60).status is Status.QUIET
