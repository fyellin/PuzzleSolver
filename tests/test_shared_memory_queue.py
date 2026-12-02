import multiprocessing
import queue
import struct
import threading
import time
from collections import deque

import pytest

from solver.shared_memory_queue import READER_WAITING, WRITING_IN_PROGRESS, SharedMemoryQueue


def test_put_get_wrapping():
    """Fill the queue, then cycle through puts/gets to exercise wrap-around."""
    my_queue = deque()
    task_queue = SharedMemoryQueue(size=1000)

    count = 0

    def get_item():
        nonlocal count
        count -= 1
        return [count] * 200

    try:
        while True:
            temp = get_item()
            task_queue.put(temp, False)
            my_queue.append(temp)
    except queue.Full:
        pass

    count = len(my_queue)
    for _i in range(5000 * count):
        assert task_queue.get() == my_queue.popleft()
        temp = get_item()
        task_queue.put(temp, False)
        my_queue.append(temp)

    while my_queue:
        assert task_queue.get() == my_queue.popleft()

    with pytest.raises(queue.Empty):
        task_queue.get(False)

    task_queue.close(True)


# ---------------------------------------------------------------------------------------
# Everything below is new: validation, blocking behavior, error handling and multiprocessing.
# ---------------------------------------------------------------------------------------

@pytest.fixture
def task_queue():
    my_queue = SharedMemoryQueue(size=1000)
    yield my_queue
    my_queue.close(True)


class _Unpicklable:
    """Pickles fine, but raises when it is unpickled."""
    def __reduce__(self):
        return _fail, ()


def _fail():
    raise RuntimeError("cannot unpickle")


def _producer(task_queue, start, count):
    for i in range(start, start + count):
        task_queue.put(i)
    task_queue.close()


@pytest.mark.parametrize('block', [True, False])
def test_put_too_large_raises(task_queue, block):
    with pytest.raises(ValueError):
        # The operating system may round the shared memory up, so ask for the real size.
        task_queue.put('x' * len(task_queue.data), block)


def test_size_is_rounded_up():
    with SharedMemoryQueue(size=1001) as odd_queue:
        for i in range(100):
            odd_queue.put([i] * 20)
            assert odd_queue.get() == [i] * 20


def test_size_too_small():
    with pytest.raises(ValueError):
        SharedMemoryQueue(size=100)


def test_task_done_too_many_times(task_queue):
    task_queue.put(1)
    task_queue.get()
    task_queue.task_done()
    with pytest.raises(ValueError):
        task_queue.task_done()


def test_join_waits_for_task_done(task_queue):
    task_queue.put(1)
    finished = threading.Event()

    def joiner():
        task_queue.join()
        finished.set()

    thread = threading.Thread(target=joiner)
    thread.start()
    task_queue.get()
    assert not finished.wait(0.2)  # taken, but not yet marked done
    task_queue.task_done()
    assert finished.wait(5)
    thread.join()


def test_blocking_put_wakes_when_space_is_freed(task_queue):
    values = []
    try:
        while True:
            value = [0] * 100  # always the same size, so 'late' below cannot slip into a gap
            task_queue.put(value, False)
            values.append(value)
    except queue.Full:
        pass
    assert values

    put_finished = threading.Event()

    def blocked_put():
        task_queue.put([1] * 100)
        put_finished.set()

    thread = threading.Thread(target=blocked_put)
    thread.start()
    assert not put_finished.wait(0.2)  # still full
    assert task_queue.get() == values[0]
    assert put_finished.wait(5)
    thread.join()
    for value in values[1:]:
        assert task_queue.get() == value
    assert task_queue.get() == [1] * 100


def test_get_waits_for_write_in_progress(task_queue):
    """
    A put copies its data outside the lock, so a get can find a record that is claimed but not
    yet written.  We fake that state by hand: reset the flag the way put would after copying.
    """
    task_queue.put('hello')
    header = '<II'
    size, flags = struct.unpack_from(header, task_queue.data, 0)
    struct.pack_into(header, task_queue.data, 0, size, flags | WRITING_IN_PROGRESS)

    results = []
    thread = threading.Thread(target=lambda: results.append(task_queue.get()))
    thread.start()
    for _ in range(500):  # wait until the getter has noticed and announced that it's waiting
        _, flags = struct.unpack_from(header, task_queue.data, 0)
        if flags & READER_WAITING:
            break
        time.sleep(0.01)
    assert flags & READER_WAITING
    assert not results

    with task_queue.state_lock:
        size, flags = struct.unpack_from(header, task_queue.data, 0)
        struct.pack_into(header, task_queue.data, 0, size, flags & ~WRITING_IN_PROGRESS)
        task_queue.waiting_for_write.notify_all()
    thread.join(5)
    assert results == ['hello']


def test_failed_unpickle_still_releases_space(task_queue):
    task_queue.put(_Unpicklable())
    with pytest.raises(RuntimeError):
        task_queue.get()
    # If the bad record leaked, the ring would fill up within a few rounds.
    for i in range(200):
        task_queue.put([i] * 50, False)
        assert task_queue.get() == [i] * 50


def test_stats(task_queue):
    for i in range(3):
        task_queue.put(i)
    task_queue.get()
    stats = task_queue.stats()
    assert stats['max_count'] == 3
    assert stats['total_size'] > 0
    assert stats['put_full'] == 0


def test_multiple_producer_processes():
    producer_count, items_per_producer = 2, 500
    with SharedMemoryQueue(size=2000) as shared_queue:  # small, so producers block and wrap around
        producers = [multiprocessing.Process(target=_producer,
                                             args=(shared_queue, i * items_per_producer,
                                                   items_per_producer))
                     for i in range(producer_count)]
        for producer in producers:
            producer.start()
        received = [shared_queue.get() for _ in range(producer_count * items_per_producer)]
        for producer in producers:
            producer.join(30)
            assert producer.exitcode == 0
        assert sorted(received) == list(range(producer_count * items_per_producer))
        # Each producer's own values must stay in order.
        for i in range(producer_count):
            mine = [x for x in received if i * items_per_producer <= x < (i + 1) * items_per_producer]
            assert mine == sorted(mine)
