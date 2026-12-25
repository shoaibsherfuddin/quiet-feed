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


BAD = "bad"  # Arrives after a second and cannot be read.


def busy(minutes, arrives, clock=lambda minute: 0, restart=None):
    """Ten events a minute. `arrives(minute, n)` is the delay in seconds, None for a loss or BAD.

    `clock(minute)` is how many seconds the clock of the source is ahead.
    """
    signals = []
    monitor = Monitor()
    for minute in range(minutes + 1):
        at, ahead = minute * MINUTE, clock(minute)
        made = 10 * (minute - (restart if restart is not None and minute >= restart else 0))
        signals.append((at, monitor.heartbeat, (S, at + ahead, made, at)))
        for n in range(10):
            real, delay = at + 5 * n + 1, arrives(minute, n)
            if delay == BAD:
                signals.append((real + 1, monitor.unreadable, (S, real + 1)))
            elif delay is not None:
                arrived = real + delay
                signals.append(
                    (arrived, monitor.event, (S, f"{minute}.{n}", real + ahead, arrived))
                )
    for arrived, send, arguments in sorted(signals, key=lambda signal: signal[0]):
        if arrived <= minutes * MINUTE:
            send(*arguments)
    return monitor.verdict(S, minutes * MINUTE)


@pytest.mark.parametrize("ahead", [-3600, -600, -180, 180, 600, 3600])
def test_a_wrong_clock_is_neither_a_loss_nor_a_delay(ahead):
    verdict = busy(60, lambda minute, n: 1, clock=lambda minute: ahead)
    assert (verdict.status, verdict.missing) == (Status.HEALTHY, 0)


@pytest.mark.parametrize("ahead", [-600, 600])
def test_a_wrong_clock_does_not_hide_a_delay(ahead):
    late = busy(60, lambda minute, n: 7 * MINUTE if minute > 40 else 1, clock=lambda minute: ahead)
    assert late.status is Status.DELAYED
    assert "about 7 minutes" in late.reason


@pytest.mark.parametrize("restart", [None, 60])
@pytest.mark.parametrize("step", [-3600, -600, -120, 600, 3600])
def test_setting_the_clock_is_not_a_loss(step, restart):
    for minutes in range(63, 125, 3):
        verdict = busy(
            minutes, lambda minute, n: 1, lambda minute: step if minute >= 60 else 0, restart
        )
        assert (verdict.status, verdict.missing) == (Status.HEALTHY, 0), minutes


def test_a_loss_after_the_clock_was_set_back_is_noticed():
    verdict = busy(
        90, lambda minute, n: None if minute >= 70 else 1, lambda minute: -3600 * (minute >= 60)
    )
    assert verdict.status.alarm
    assert verdict.missing >= 150


def test_one_late_heartbeat_does_not_make_the_monitor_forget_a_loss():
    feed = Feed().run(0, 30).run(30, 40, arrive=False).run(40, 45)
    feed.monitor.heartbeat(S, 44 * MINUTE - 90, 43, arrived=44 * MINUTE + 40)
    assert feed.at(45).status is Status.DROPPED


def test_old_unreadable_events_do_not_hide_a_new_loss():
    def arrives(minute, n):
        return BAD if 10 <= minute < 20 else None if minute >= 55 else 1

    verdict = busy(62, arrives)
    assert verdict.status is Status.UNKNOWN
    assert verdict.missing == 50


def test_unreadable_events_explain_only_as_many_missing_ones():
    def arrives(minute, n):
        return None if 30 <= minute < 40 and n < 5 else BAD if 30 <= minute < 40 else 1

    assert busy(45, arrives).missing == 50


def test_a_few_late_events_do_not_excuse_an_old_loss():
    def arrives(minute, n):
        return None if 15 <= minute < 25 else 150 if minute == 55 and n < 2 else 1

    verdict = busy(60, arrives)
    assert verdict.status is Status.DROPPED
    assert verdict.missing == 100


def test_events_that_are_late_by_more_than_the_deadline_are_still_delayed():
    assert busy(90, lambda minute, n: 40 * MINUTE).status is Status.DELAYED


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
    verdict = busy(60, lambda minute, n: 1 if minute < 30 else None, clock=lambda minute: -3600)
    assert verdict.missing > 200
    assert verdict.status.alarm


def test_a_source_that_restarts_and_does_nothing_is_quiet():
    feed = Feed().run(0, 30).run(30, 55, events=False)
    feed.made = 0
    assert feed.run(55, 60, events=False).at(60).status is Status.QUIET
