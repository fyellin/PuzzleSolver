import hashlib
import pickle
import queue
import struct
from multiprocessing import Condition, Lock, RLock, shared_memory
from typing import Any, Self

# These are protected by state_lock
START_OFFSET = 0
END_OFFSET = 1
NEXT_GET_OFFSET = 2
QSIZE_OFFSET = 3
TASK_NOT_DONE_OFFSET = 4
GET_COUNT_OFFSET = 5
PUT_COUNT_OFFSET = 6
GET_WAIT_COUNT_OFFSET = 7
PUT_FULL_COUNT_OFFSET = 8

# These are protected by stats_lock
MAX_COUNT_OFFSET = 10
MAX_LENGTH_OFFSET = 11
TOTAL_SIZE_OFFSET = 13

STATE_SLOTS = 16  # The number of 8-byte integers reserved at the end of the shared memory

NORMAL_SIZE = 0
WRITING_IN_PROGRESS = 1  # a PUT has allocated this spot, but not written to it yet
READER_WAITING = 2  # a GET wants this spot and is waiting for a PUT to finish.
WAITING_FOR_GC = 4  # a GET has read this data, and it can be gc-ed when possible.


class SharedMemoryQueue[T]:
    """
    A joinable FIFO queue, shared between processes, that lives in one block of shared memory.

    The block ends with STATE_SLOTS 8-byte integers of shared state (see the *_OFFSET constants).
    The rest is a ring buffer of records.  Each record is an 8-byte header followed by a pickled
    value, padded so that every record starts on an 8-byte boundary.  The header holds the size
    of the pickle and a set of flags (WRITING_IN_PROGRESS, READER_WAITING, WAITING_FOR_GC).
    A record can wrap around the end of the ring buffer.

    Values are pickled and copied outside the lock, so producers and consumers only contend
    while claiming and releasing space.
    """

    def __init__(self, *, size: int, debug: bool = False) -> None:
        state_bytes = STATE_SLOTS * 8
        # Record offsets are wrapped modulo the data size, so keep everything 8-byte aligned.
        size = (size + 7) & ~7
        if size <= state_bytes:
            raise ValueError(f'size must be larger than {state_bytes}')
        self.memory = shared_memory.SharedMemory(create=True, size=size)
        self.state_lock = RLock()
        self.stats_lock = Lock()
        self.print_lock = Lock()
        self.is_not_full = Condition(self.state_lock)
        self.is_not_empty = Condition(self.state_lock)
        self.all_tasks_done = Condition(self.state_lock)
        self.waiting_for_write = Condition(self.state_lock)
        self.state, self.data = self.__initialize_buffers()
        for i in range(len(self.state)):
            self.state[i] = 0
        self.debug = debug
        self.hasher = hashlib.sha1

    def get(self, block: bool = True) -> T:
        state = self.state
        data = self.data
        data_size = len(self.data)
        with self.state_lock:
            while (qsize := state[QSIZE_OFFSET]) <= 0:
                if not block:
                    raise queue.Empty
                else:
                    state[GET_WAIT_COUNT_OFFSET] += 1
                    self.is_not_empty.wait()
                    state[GET_WAIT_COUNT_OFFSET] -= 1
            read_start = self.state[NEXT_GET_OFFSET]
            size, flags = struct.unpack_from("II", data, read_start)
            pickle_start = (read_start + 8) % data_size
            pickle_end = pickle_start + size  # it may be larger than data_size

            state[GET_COUNT_OFFSET] = get_count = state[GET_COUNT_OFFSET] + 1
            state[QSIZE_OFFSET] = qsize - 1
            state[NEXT_GET_OFFSET] = ((pickle_end + 7) & ~7) % data_size

            if flags & WRITING_IN_PROGRESS:
                struct.pack_into("II", data, read_start, size, flags | READER_WAITING)
                if self.debug:
                    with self.print_lock:
                        print(f"GET #{get_count}: Waiting for write to {pickle_start}-{pickle_end}")
                while flags & WRITING_IN_PROGRESS:
                    self.waiting_for_write.wait()
                    _size, flags, = struct.unpack_from("II", data, read_start)
                if self.debug:
                    with self.print_lock:
                        print(f"GET #{get_count}: Write is finished {read_start}-{pickle_end})")

        if pickle_end <= data_size:
            pickled_result = data[pickle_start:pickle_end]
        else:
            pickled_result = bytearray(size)
            middle = data_size - pickle_start
            pickled_result[0:middle] = data[pickle_start:]
            pickled_result[middle:] = data[:size - middle]
        try:
            result = pickle.loads(pickled_result)
            if self.debug:
                with self.print_lock:
                    print(f"GET #{get_count}: {pickle_start - 8:,} - {pickle_end:,} "
                          f"(size={size:,}) {self.hasher(pickled_result).hexdigest()}")
        except pickle.UnpicklingError:
            with self.print_lock:
                print(f"GET ERROR #{get_count}: "
                      f"{pickle_start - 8:,} - {pickle_end:,} (size={size:,}) "
                      f"{self.hasher(pickled_result).hexdigest()}")
            raise
        finally:
            # Even if the value can't be unpickled, the space must be given back, or the
            # ring buffer would eventually fill up with records that are never reclaimed.
            del pickled_result
            self._release(read_start, size)
        return result

    def _release(self, read_start: int, size: int) -> None:
        """Marks a record as read, and reclaims all the consecutive read records at the start."""
        state = self.state
        data = self.data
        data_size = len(data)
        with self.state_lock:
            struct.pack_into("II", data, read_start, size, WAITING_FOR_GC)
            initial_start = start = state[START_OFFSET]
            next_read = state[NEXT_GET_OFFSET]
            while start != next_read:
                record_size, flags = struct.unpack_from("II", data, start)
                if not (flags & WAITING_FOR_GC):
                    break
                start = ((start + record_size + 8 + 7) & ~7) % data_size
            if start != initial_start:
                if start == state[END_OFFSET]:
                    state[START_OFFSET] = state[END_OFFSET] = state[NEXT_GET_OFFSET] = 0
                else:
                    state[START_OFFSET] = start
                self.is_not_full.notify_all()

    def put(self, value: T, block: bool = True) -> None:
        state = self.state
        data = self.data
        data_size = len(data)

        pickled_value = pickle.dumps(value)
        size = len(pickled_value)
        full_size = (8 + size + 7) & ~7
        if full_size >= data_size:
            # It could never fit, and a blocking put would wait forever.
            raise ValueError(f"A value of {size:,} bytes cannot fit in a queue of "
                             f"{data_size:,} bytes")
        with self.state_lock:
            while True:
                start, end = state[START_OFFSET], state[END_OFFSET]
                if end + full_size < start + (0 if start > end else data_size):
                    # We have space
                    break
                elif block:
                    self.is_not_full.wait()
                else:
                    state[PUT_FULL_COUNT_OFFSET] += 1
                    raise queue.Full

            # Claim our space in the queue.
            state[QSIZE_OFFSET] = qsize = state[QSIZE_OFFSET] + 1
            state[PUT_COUNT_OFFSET] = put_count = state[PUT_COUNT_OFFSET] + 1
            state[TASK_NOT_DONE_OFFSET] = state[TASK_NOT_DONE_OFFSET] + 1

            state[END_OFFSET] = (end + full_size) % data_size
            struct.pack_into("II", data, end, size, WRITING_IN_PROGRESS)
            self.is_not_empty.notify()

        # Do the actual copying of the data outside the lock. We own the bytes
        pickle_start = (end + 8) % data_size
        pickle_end = pickle_start + size  # may go over data_size
        if pickle_end <= data_size:
            data[pickle_start:pickle_end] = pickled_value
        else:
            first_size = data_size - pickle_start
            pickled_value = memoryview(pickled_value)  # so that slicing doesn't copy
            data[pickle_start:] = pickled_value[0:first_size]
            data[:size - first_size] = pickled_value[first_size:]

        with self.state_lock:
            _, flags = struct.unpack_from("II", data, end)
            flags &= ~WRITING_IN_PROGRESS
            struct.pack_into("II", data, end, size, flags)
            if flags & READER_WAITING:
                self.waiting_for_write.notify_all()
                if self.debug:
                    with self.print_lock:
                        print(f"PUT FOR GETTER#{put_count}: {end:,} - {pickle_end:,} "
                              f"(size={size:,}) {self.hasher(pickled_value).hexdigest()}")
        with self.stats_lock:
            state[MAX_COUNT_OFFSET] = max(state[MAX_COUNT_OFFSET], qsize)
            state[MAX_LENGTH_OFFSET] = max(state[MAX_LENGTH_OFFSET], size)
            state[TOTAL_SIZE_OFFSET] += size

        if self.debug:
            with self.print_lock:
                print(f"PUT #{put_count}: {end:,} - {pickle_end:,} "
                      f"(size={size:,}) {self.hasher(pickled_value).hexdigest()}")

    def is_get_waiting(self) -> bool:
        with self.state_lock:
            return self.state[GET_WAIT_COUNT_OFFSET] > 0

    def task_done(self) -> None:
        with self.state_lock:
            value = self.state[TASK_NOT_DONE_OFFSET] - 1
            if value < 0:
                raise ValueError("task_done() called too many times")
            self.state[TASK_NOT_DONE_OFFSET] = value
            if value == 0:
                self.all_tasks_done.notify_all()

    def join(self) -> None:
        with self.all_tasks_done:
            while self.state[TASK_NOT_DONE_OFFSET] > 0:
                self.all_tasks_done.wait()

    def stats(self) -> dict[str, int]:
        """Returns the most items queued at once, the largest and total pickle sizes, etc."""
        with self.state_lock, self.stats_lock:
            state = self.state
            return {
                "max_count": state[MAX_COUNT_OFFSET],
                "max_length": state[MAX_LENGTH_OFFSET],
                "put_full": state[PUT_FULL_COUNT_OFFSET],
                "total_size": state[TOTAL_SIZE_OFFSET],
            }

    def close(self, last: bool = False) -> None:
        """Every process should call close().  The last one passes last=True to free the memory."""
        self.data = self.state = None
        self.memory.close()
        if last:
            self.memory.unlink()

    def __getstate__(self) -> dict[str, Any]:
        state = self.__dict__.copy()
        del state['state']
        del state['data']
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__dict__.update(state)
        self.state, self.data = self.__initialize_buffers()

    def __initialize_buffers(self):
        buffer = self.memory.buf
        state = buffer.cast("Q")[-STATE_SLOTS:]
        data = buffer[:-state.nbytes]
        return state, data

    def __str__(self) -> str:
        state = self.state
        count, start, end, not_done = [
            state[i] for i in (QSIZE_OFFSET, START_OFFSET, END_OFFSET, TASK_NOT_DONE_OFFSET)]
        return f"<Queue {count=:,} {not_done=:,} range = {start:,} - {end:,}>"

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close(True)

