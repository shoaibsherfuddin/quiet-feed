"""Five feeds that go silent in the same minute, for five different reasons."""

from quiet_feed.monitor import MINUTE, Monitor

FEEDS = {
    "badge-doors": "nobody came through a door",
    "vpn": "the collector was stuck until 10:25",
    "dns": "a full disk threw the events away",
    "proxy": "an update changed the log format",
    "laptop-17": "the network cable was pulled",
}
SILENT = 60  # 10:00, in minutes after 9:00.
STUCK = 85


def monitor_at(minute: int) -> Monitor:
    """A monitor that has seen everything that arrived until this minute."""
    monitor = Monitor()
    now = minute * MINUTE
    for feed in FEEDS:
        made = 0
        for m in range(minute + 1):
            at = m * MINUTE
            silent = m >= SILENT
            if not (feed == "laptop-17" and silent) and at <= now:
                monitor.heartbeat(feed, at, made)
            if feed == "badge-doors" and silent:
                continue
            made += 1
            made_at, arrived = at + 20, at + 21
            if silent and feed in ("dns", "laptop-17"):
                continue
            if feed == "vpn" and SILENT <= m < STUCK:
                arrived = STUCK * MINUTE + 1
            if arrived > now:
                continue
            if feed == "proxy" and silent:
                monitor.unreadable(feed, arrived)
            else:
                monitor.event(feed, f"{feed}-{m}", made_at, arrived)
    return monitor


def run() -> None:
    print("Five feeds stop giving usable events at 10:00.")
    for minute in (61, 80, 86, 95):
        monitor = monitor_at(minute)
        print(f"\n{9 + minute // 60}:{minute % 60:02}")
        for feed in FEEDS:
            verdict = monitor.verdict(feed, minute * MINUTE)
            print(f"  {feed:<12} {verdict.status:<10} {verdict.reason}")
    print("\nWhat had really happened:")
    for feed, story in FEEDS.items():
        print(f"  {feed:<12} {story}")
