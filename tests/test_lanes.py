from __future__ import annotations

import threading

from conftest import FakeClock
from triptych.jobs import Priority, WorkQueue
from triptych.lanes import BACKOFF_S, Lanes, Load, lane_bounds


def test_an_interactive_job_runs_while_every_general_worker_is_busy() -> None:
    release = threading.Event()
    started = threading.Event()
    queue = WorkQueue(1, interactive_workers=1)
    try:

        def bulk() -> str:
            started.set()
            release.wait(5)
            return "bulk"

        busy = queue.submit("bulk", Priority.THUMB, bulk)
        assert started.wait(5)
        queued = queue.submit("more-bulk", Priority.USER_JOB, lambda: "later")
        opened = queue.submit("open", Priority.INTERACTIVE, lambda: "opened")
        assert opened.result(timeout=5) == "opened"
        assert not queued.done()
        release.set()
        assert busy.result(timeout=5) == "bulk"
        assert queued.result(timeout=5) == "later"
    finally:
        release.set()
        queue.stop()


def test_interactive_jobs_run_newest_first_and_a_repeat_request_moves_to_the_front() -> None:
    queue = WorkQueue(0)
    ran: list[str] = []
    for name in ("passed-1", "passed-2", "on-screen"):
        queue.submit(name, Priority.INTERACTIVE, lambda name=name: ran.append(name))
    queue.submit("warm", Priority.PREVIEW, lambda: ran.append("warm"))
    queue.submit("passed-1", Priority.INTERACTIVE, lambda: ran.append("duplicate"))
    queue.drain()
    assert ran == ["passed-1", "on-screen", "passed-2", "warm"]


def test_the_queue_grows_and_shrinks_its_general_workers() -> None:
    queue = WorkQueue(1)
    try:
        gate = threading.Event()
        running = threading.Semaphore(0)

        def job() -> None:
            running.release()
            gate.wait(5)

        queue.resize(3)
        futures = [queue.submit(i, Priority.USER_JOB, job) for i in range(3)]
        for _ in range(3):
            assert running.acquire(timeout=5)
        gate.set()
        for f in futures:
            f.result(timeout=5)
        queue.resize(1)
        assert queue.workers == 1
        assert queue.submit("after", Priority.USER_JOB, lambda: 7).result(timeout=5) == 7
    finally:
        queue.stop()


def test_reserve_keeps_lower_ceilings_than_throughput() -> None:
    reserve, throughput = lane_bounds("reserve", 8), lane_bounds("throughput", 8)
    for name in ("cpu", "network", "disk"):
        assert reserve[name].ceiling < throughput[name].ceiling
    assert reserve["cpu"].ceiling == 4
    assert throughput["cpu"].ceiling == 7
    assert lane_bounds("reserve", 1)["cpu"].ceiling == 1


def test_switching_policy_resizes_the_cpu_lane() -> None:
    sizes: list[int] = []
    lanes = Lanes("reserve", cpus=8, sampler=lambda: Load(0.1, 0.9))
    lanes.on_cpu_limit = sizes.append
    assert lanes.cpu.limit == 4
    assert lanes.export_threads() == 4
    lanes.set_policy("throughput")
    assert lanes.cpu.limit == 7
    assert lanes.export_threads() == 8
    assert sizes == [7]


def test_heavy_load_shrinks_cpu_work_and_spare_capacity_grows_it_back() -> None:
    load = Load(cpu=2.0, free_memory=0.5)
    lanes = Lanes("reserve", cpus=8, sampler=lambda: load)
    sizes: list[int] = []
    lanes.on_cpu_limit = sizes.append
    lanes.cpu_demand = lambda: 100
    lanes.tune()
    lanes.tune()
    assert lanes.cpu.limit == 2
    load = Load(cpu=0.2, free_memory=0.5)
    lanes.tune()
    assert lanes.cpu.limit == 3
    assert sizes == [3, 2, 3]


def test_low_memory_counts_as_overloaded() -> None:
    lanes = Lanes("throughput", cpus=4)
    assert lanes.overloaded(Load(cpu=0.1, free_memory=0.05))
    assert not lanes.overloaded(Load(cpu=1.0, free_memory=0.5))
    assert Lanes("reserve", cpus=4).overloaded(Load(cpu=1.0, free_memory=0.5))


def test_a_rate_limit_backs_off_only_the_network_lane_until_the_cooldown_ends() -> None:
    clock = FakeClock()
    lanes = Lanes("throughput", cpus=8, sampler=lambda: Load(0.1, 0.9), clock=clock)
    assert lanes.network.limit == 12
    lanes.network.backoff()
    assert lanes.network.limit == 6
    assert lanes.disk.limit == 6 and lanes.cpu.limit == 7
    lanes.network.grow()
    assert lanes.network.limit == 6
    clock.advance(BACKOFF_S + 1)
    lanes.network.grow()
    assert lanes.network.limit == 7


def test_slow_disk_writes_shrink_the_disk_lane() -> None:
    lanes = Lanes("throughput", cpus=8, sampler=lambda: Load(0.1, 0.9))
    for _ in range(10):
        lanes.disk.observe(2.0, 1 << 20)
    lanes.tune()
    assert lanes.disk.limit == 5


def test_a_lane_never_runs_more_than_its_limit_at_once() -> None:
    lanes = Lanes("reserve", cpus=8)
    assert lanes.network.limit == 4
    inside = 0
    peak = 0
    lock = threading.Lock()
    go = threading.Event()

    def work() -> None:
        nonlocal inside, peak
        with lanes.network.slot():
            with lock:
                inside += 1
                peak = max(peak, inside)
            go.wait(0.05)
            with lock:
                inside -= 1

    threads = [threading.Thread(target=work) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert peak <= 4


def test_a_waiting_transcode_never_holds_a_general_worker() -> None:
    release = threading.Event()
    started = threading.Event()
    queue = WorkQueue(1, transcode_workers=1)
    try:

        def encode() -> None:
            started.set()
            release.wait(5)

        first = queue.submit(("proxy", 1), Priority.TRANSCODE, encode, pool="transcode")
        waiting = queue.submit(("proxy", 2), Priority.TRANSCODE, encode, pool="transcode")
        assert started.wait(5)
        assert queue.submit("extract", Priority.USER_JOB, lambda: "extracted").result(timeout=5) == "extracted"
        assert not waiting.done()
        release.set()
        first.result(timeout=5)
        waiting.result(timeout=5)
    finally:
        release.set()
        queue.stop()


def test_user_jobs_run_before_thumbnails_and_thumbnails_before_other_previews() -> None:
    queue = WorkQueue(0)
    ran: list[str] = []
    queue.submit("reel", Priority.PREVIEW, lambda: ran.append("reel"))
    queue.submit("thumb", Priority.THUMB, lambda: ran.append("thumb"))
    queue.submit("extract", Priority.USER_JOB, lambda: ran.append("extract"))
    queue.submit("visible", Priority.INTERACTIVE, lambda: ran.append("visible"))
    queue.drain()
    assert ran == ["visible", "extract", "thumb", "reel"]
