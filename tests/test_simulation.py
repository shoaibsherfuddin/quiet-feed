"""The simulated day, the scoring and the command line."""

import json

import pytest

from quiet_feed import cli
from quiet_feed.evaluate import evaluate
from quiet_feed.monitor import Status
from quiet_feed.simulate import FAULTS, Beat, Event, day


def test_a_day_is_repeatable_and_in_order_of_arrival():
    one, two = day(3), day(3)
    assert one == two and one != day(4)
    arrivals = [s.arrived for s in one.signals]
    assert arrivals == sorted(arrivals)


@pytest.mark.parametrize("seed", range(5))
def test_faults_do_what_they_say(seed):
    run = day(seed)
    for fault in run.faults:
        made = [m for m in run.made if m.source == fault.source and fault.start <= m.at < fault.end]
        got = {s.id for s in run.signals if isinstance(s, Event)}
        lost = [m for m in made if m.id not in got]
        if fault.kind in ("drop all", "cut off"):
            assert len(lost) == len(made)
        if fault.kind in ("delay", "stall", "heartbeats lost"):
            assert not lost
        if fault.kind in ("cut off", "heartbeats lost"):
            assert not [
                s
                for s in run.signals
                if isinstance(s, Beat)
                and s.source == fault.source
                and fault.start <= s.at < fault.end
            ]


def test_without_faults_there_is_next_to_no_alarm():
    result = evaluate(seeds=range(3), faults=False)
    assert result.monitor.false_alarms_per_day < 0.5


def test_every_kind_of_fault_is_noticed_and_named():
    result = evaluate(seeds=range(6))
    for kind in FAULTS:
        assert result.monitor.kinds[kind].noticed >= 0.6 * result.monitor.kinds[kind].count
    names = {
        "delay": Status.DELAYED,
        "drop part": Status.DROPPED,
        "drop all": Status.DROPPED,
        "malformed": Status.MALFORMED,
    }
    for kind, status in names.items():
        assert result.monitor.kinds[kind].named_as(status) >= 0.6
    assert result.monitor.kinds["cut off"].named_as(Status.UNKNOWN) == 1
    assert result.monitor.kinds["delay"].named_as(Status.DROPPED) <= 0.2
    assert result.monitor.false_alarms_per_day < 0.5 < result.timers[60].false_alarms_per_day


def test_demo_gives_five_silent_feeds_five_answers(capsys):
    assert cli.main(["demo"]) == 0
    text = capsys.readouterr().out
    for status in ("quiet", "delayed", "dropped", "malformed", "unknown"):
        assert status in text


def lines(*rows):
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def beat(minute, made, source="dns"):
    return {"type": "heartbeat", "source": source, "at": minute * 60, "made": made}


def event(minute, name, source="dns"):
    at = minute * 60 + 5
    return {"type": "event", "source": source, "id": name, "at": at, "arrived": at + 1}


def test_check_reads_a_file_and_exits_by_what_it_found(tmp_path, capsys):
    path = tmp_path / "signals.jsonl"
    path.write_text(lines(*(beat(m, 0) for m in range(30))))
    assert cli.main(["check", str(path), "--at", "1800"]) == 0
    assert "quiet" in capsys.readouterr().out
    path.write_text(lines(*(beat(m, 9 * m) for m in range(60))))
    assert cli.main(["check", str(path), "--at", "3600"]) == 1
    assert "dropped" in capsys.readouterr().out


def test_check_does_not_need_the_lines_in_order(tmp_path, capsys):
    rows = [beat(m, m) for m in range(30)] + [event(m, f"e{m}") for m in range(30)]
    for n, order in enumerate((rows, rows[::-1])):
        path = tmp_path / f"{n}.jsonl"
        path.write_text(lines(*order))
        assert cli.main(["check", str(path), "--at", "1800"]) == 0
        assert "healthy" in capsys.readouterr().out


def test_only_a_newline_ends_a_signal(tmp_path, capsys):
    """JSON allows these inside a text, although Python counts them as ends of a line."""
    row = {"type": "event", "source": "door", "id": "a\u2028b\u2029c\u0085d", "at": 0}
    path = tmp_path / "signals.jsonl"
    path.write_bytes((json.dumps(row, ensure_ascii=False) + "\r\n").encode())
    assert cli.main(["check", str(path), "--at", "60"]) != 2
    assert "door" in capsys.readouterr().out


def test_check_uses_only_what_had_arrived(tmp_path, capsys):
    path = tmp_path / "signals.jsonl"
    rows = [beat(m, 0) for m in range(30)] + [event(5, "a") | {"arrived": 99_999}]
    path.write_text(lines(*rows))
    cli.main(["check", str(path), "--at", "1800"])
    assert "quiet" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "line 1"),
        ("[]", "line 1"),
        (json.dumps({"type": "pulse", "source": "x"}), "line 1"),
        (json.dumps(beat(0, -1)), "line 1"),
        (json.dumps(beat(0, 1) | {"at": "noon"}), "line 1"),
        ("", "no signals"),
    ],
)
def test_check_refuses_a_file_it_does_not_understand(tmp_path, capsys, text, message):
    path = tmp_path / "signals.jsonl"
    path.write_text(text)
    assert cli.main(["check", str(path), "--at", "60"]) == 2
    assert message in capsys.readouterr().err


def test_check_reports_a_missing_file(tmp_path, capsys):
    assert cli.main(["check", str(tmp_path / "no"), "--at", "60"]) == 2
    assert "cannot read" in capsys.readouterr().err
