# quiet-feed

**A log source has gone silent. Did nothing happen, or are you blind?**

Five feeds stop giving usable events at 10:00. To an alarm that only watches for silence, four of them look the same and the fifth looks fine. This is what `quiet-feed` says at 10:20 and 10:35, and what had really happened:

| Feed | 10:20 | 10:35 | The truth |
| --- | --- | --- | --- |
| badge-doors | **quiet**: running, made no events | **quiet** | nobody came through a door |
| vpn | **unknown**: 18 events missing, late or lost? | **delayed**: about 14 minutes late | the collector was stuck until 10:25 |
| dns | **unknown**: 18 events missing, late or lost? | **dropped**: 33 missing, some for over 30 minutes | a full disk threw them away |
| proxy | **malformed**: 10 of 10 cannot be read | **malformed** | an update changed the format |
| laptop-17 | **unknown**: no events and no heartbeats | **unknown** | the network cable was pulled |

At 10:20 nobody can know whether the VPN events are late or lost, so it does not pretend to. And for the laptop, *unknown* stays the right answer however long you wait: idle, switched off and cut off look the same from here.

## Run it

You need [uv](https://docs.astral.sh/uv/). There are no other dependencies, and all data is invented.

```console
$ git clone https://github.com/shoaibsherfuddin/quiet-feed && cd quiet-feed
$ uv run quiet-feed demo
$ uv run quiet-feed check examples/signals.jsonl --at 2400
badge-doors      quiet      the source is running and made no events
dns              dropped    6 events are missing, although newer ones have arrived
laptop-17        unknown    neither events nor heartbeats arrive: idle, switched off or cut off
$ echo $?
1
```

The exit code is 0 if every source is healthy or quiet, 1 if one is not and 2 if the file cannot be read. `--at` is the moment of the question in seconds. Anything that arrived later is ignored, so you can ask what was known at any time.

## The evidence

```json
{"type": "event", "source": "dns", "id": "dns-7", "at": 440, "arrived": 441}
{"type": "heartbeat", "source": "dns", "at": 480, "made": 8}
{"type": "unreadable", "source": "proxy", "arrived": 512}
```

Events come through the log pipeline. **Heartbeats take a different way and carry a count** of the events the source has made. That count is what makes silence readable:

| Heartbeats | Events | Answer |
| --- | --- | --- |
| count stands still | none | quiet |
| count rises | all arrive in time | healthy |
| count rises | arrive long after they were made | delayed |
| count rises | missing, newer ones have arrived, no late ones are coming in | dropped |
| count rises | missing for over 30 minutes, and what still comes in is not that late | dropped |
| count rises | missing, nothing else known yet | unknown |
| any | arrive, but cannot be read | malformed |
| none | any | unknown |

Counts are compared between neighbouring heartbeats on the source's own clock, and delays are measured against the heartbeats, so a wrong clock looks neither like a loss nor like a delay. If the clock is set back, a later heartbeat has an earlier time, and the comparison starts again from there. A restart, where the count begins again, is not a loss either. An event that is delivered twice counts once, because otherwise a duplicate would hide a lost event.

## How well does it work?

200 invented days with six sources, from 20 events a minute down to 3 an hour. Each source has one fault a day, and also pauses when nothing happens. Every minute the monitor and three simple silence timers are asked. The table shows how many faults were noticed while they lasted, and the median time until then.

| Fault | Cases | quiet-feed | 5 min silence | 15 min silence | 60 min silence |
| --- | --- | --- | --- | --- | --- |
| delay | 170 | 88%, 4 min | 100%, 5 min | 71%, 13 min | 11% |
| stall, then all at once | 141 | 89%, 4 min | 99%, 5 min | 99%, 15 min | 13% |
| half are lost | 146 | **85%, 5 min** | 49%, 6 min | 27%, 15 min | 6% |
| all are lost | 152 | 88%, 4 min | 100%, 4 min | 100%, 14 min | 17% |
| unreadable | 145 | **86%, 2 min** | 37%, 9 min | 17%, 19 min | 1% |
| cut off | 160 | 100%, 3 min | 100%, 5 min | 100%, 15 min | 25% |
| only heartbeats lost | 163 | 100%, 3 min | 59% | 47% | 19% |
| **False alarms per source and day** | | **under 0.01** | **23** | **8.7** | **3.2** |

**Read these numbers with care:**

- The silence timers notice a lot because they are nearly always ringing. An alarm that was already on when the fault began counts as noticed, which is generous to them.
- **Almost no false alarms is too good to be true.** The invented days keep to what the monitor assumes: a heartbeat every minute, one in a hundred lost, delays that rarely exceed two minutes. Real pipelines do not.
- Most misses, 81 of 97, are from the source that makes three events an hour. Fewer than three missing events are not reported.
- **It can be wrong about "lost".** In 55% of the stalls it said *dropped* at some point although the events came later, because many stalls last longer than its 30-minute deadline. A longer deadline would make real losses *unknown* for longer.

`uv run quiet-feed evaluate --days 200` repeats this in a minute or two.

## What the test runs changed

At first, one newer event was proof enough that the older ones were lost. The evaluation showed that this was wrong in 65% of the delays: when a delay ends, new events overtake those still on their way. Now nothing is called lost while late events keep coming in, and that mistake is down to 4%.

**What the evaluation could not show:** in the invented days every clock is right and a source has only one fault. A later review with cases made by hand found four wrong answers: a clock that was set back looked like hundreds of lost events, a slow clock looked like a delay, an old burst of unreadable events hid a new loss, and two late events excused a hundred lost ones. All four are repaired and tested. The table above did not change at all, and only 2 of 108,000 single answers did. An evaluation only finds what its data contains.

## Limits

- **Quiet means that the source says so.** If somebody switches off logging on a machine, or controls it, the heartbeat still says "no events". This monitor does not notice an unusual silence, only a missing event.
- Heartbeats must really take another way. If they share the pipeline, one fault takes both and most answers become *unknown*.
- Nobody knows which event an unreadable one was. Each explains one missing event from shortly before it arrived, so a loss at the same time looks smaller than it is.
- When a clock is set back, or a heartbeat is more than three minutes late, what was missing until then is forgotten.
- The thresholds are constants at the top of [`monitor.py`](src/quiet_feed/monitor.py), the same for every source.
- It judges a file or a simulated clock. It is not a running service.

## Tests

`uv run pytest` runs in a few seconds and covers each row of the evidence table, duplicates, restarts, clocks that are wrong or set anew, heartbeats out of order and what each simulated fault does. MIT license.
