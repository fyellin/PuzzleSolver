"""
The 'queue' mode of EquationSolver.solve().  One worker process per CPU shares a task queue
of partially solved states, so work can be split at any depth of the search.
"""
import contextlib
import cProfile
import glob
import itertools
import multiprocessing
import os
import pstats
import queue
import tempfile
from collections import deque
from collections.abc import Sequence
from typing import TYPE_CHECKING

from .clue_types import ClueValue
from .shared_memory_queue import SharedMemoryQueue

if TYPE_CHECKING:
    from .base_solver import KnownClueDict
    from .equation_solver import EquationSolver, KnownLetterDict

type State = tuple[KnownClueDict, KnownLetterDict]
# A state, plus the clue value and letter values added by the step just completed.
type Result = tuple[KnownClueDict, ClueValue, KnownLetterDict, Sequence[int]]
# The index of the next step to carry out, and the results of the step before it.
type Task = tuple[int, Sequence[Result]]

REAL_MULTIPROCESSING = True  # Set to False to run a single worker in this process (debugging)

MAX_LOCAL_QUEUE_SIZE = 40
DEFAULT_TASK_QUEUE_SIZE = 1_000_000_000


def run_queue(solver_type: 'type[EquationSolver]', *, task_queue_size: int = DEFAULT_TASK_QUEUE_SIZE,
              profile: bool = False) -> list[State]:
    """Returns all solutions found by workers using solver_type(), which takes no arguments."""
    result_queue = multiprocessing.Queue()
    task_queue = SharedMemoryQueue[Task | None](size=task_queue_size)
    task_queue.put((0, [[{}, {}]]))
    with contextlib.ExitStack() as stack:
        profile_dir = stack.enter_context(tempfile.TemporaryDirectory()) if profile else None
        if REAL_MULTIPROCESSING:
            workers = [Worker(solver_type, task_queue, result_queue, id=i + 1,
                              profile_dir=profile_dir)
                       for i in range(os.cpu_count())]
            for worker in workers:
                worker.start()

            task_queue.join()

            for _ in workers:
                task_queue.put(None)
            for worker in workers:
                worker.join()
        else:
            Worker(solver_type, task_queue, result_queue, id=1, profile_dir=profile_dir).run()

        print(f'Task queue stats: {task_queue.stats()}', flush=True)
        task_queue.close(True)

        solutions = []
        while not result_queue.empty():
            solutions.append(result_queue.get())

        if profile_dir:
            stats = pstats.Stats()
            stats.add(*glob.glob(f'{profile_dir}/solver-*.prof'))
            stats.sort_stats('time').print_stats(30)
    return solutions


class Worker(multiprocessing.Process):
    solver: 'EquationSolver'

    def __init__(self, solver_type: 'type[EquationSolver]', task_queue: SharedMemoryQueue[Task | None],
                 result_queue: multiprocessing.Queue, *, id: int, profile_dir: str | None = None):
        super().__init__(name=f'[{id:02}]')
        self.solver_type = solver_type
        self.task_queue = task_queue
        self.result_queue = result_queue
        self.id = id
        self.profile_dir = profile_dir
        self.job = 0

    def run(self) -> None:
        profiler = cProfile.Profile() if self.profile_dir else None
        if profiler:
            profiler.enable()

        self.solver = self.solver_type()
        self.solver.prepare_to_solve(debug=False, max_debug_depth=-1)

        try:
            while True:
                try:
                    next_task = self.task_queue.get(False)
                except queue.Empty:
                    print(f'{self.name} is waiting for input', flush=True)
                    next_task = self.task_queue.get()
                    print(f'{self.name} is no longer waiting for input', flush=True)
                if next_task is None:  # Poison pill for shutdown
                    self.task_queue.task_done()
                    break
                self.job += 1
                self.worker_solve(next_task)
                self.task_queue.task_done()
        finally:
            self.task_queue.close()
            if profiler:
                profiler.disable()
                profiler.dump_stats(f'{self.profile_dir}/solver-{self.id}.prof')

    def worker_solve(self, next_task: Task) -> None:
        current_index, states = next_task
        assert states
        solver = self.solver
        task_queue = self.task_queue

        print(f'{self.name}#{self.job} READ ({current_index}, {len(states)}) {task_queue}', flush=True)

        local_queue = deque([(current_index, states)])

        queue_count = 0
        while local_queue:
            queue_count += 1
            write_count = 0
            write_total = 0

            current_index, states = local_queue.popleft()

            solver_results = self.expand_states(current_index, self.convert_state(current_index, states))
            if not solver_results:
                continue

            if current_index + 1 == len(solver.solving_order):
                finished = self.convert_state(current_index + 1, solver_results)
                solutions = [state for state in finished if solver.check_solution(*state)]
                for solution in solutions:
                    self.result_queue.put(solution)
                print(f'{self.name}#{self.job}/{queue_count} solve {len(solutions)}', flush=True)
                continue

            task_queue_full = False
            if task_queue.is_get_waiting():
                max_queue_size, batch_size = 1, 10
            else:
                max_queue_size, batch_size = MAX_LOCAL_QUEUE_SIZE, 1000
            for batch in itertools.batched(solver_results, batch_size):
                if len(local_queue) >= max_queue_size and not task_queue_full:
                    try:
                        task_queue.put((current_index + 1, batch), False)
                        write_count += 1
                        write_total += len(batch)
                        continue  # move on to next batch
                    except queue.Full:
                        task_queue_full = True  # fall through if the write fails
                local_queue.append((current_index + 1, batch))

            if write_count:
                print(f'{self.name}#{self.job}/{queue_count} WRITE '
                      f'({current_index}: {len(states):,}) -> '
                      f'({current_index + 1}: {write_total:,}) +{write_count} {task_queue}', flush=True)

    def expand_states(self, current_index: int, states: Sequence[State]) -> list[Result]:
        """Carries out step current_index on every state."""
        results = []
        for known_clues, known_letters in states:
            for clue_value, letter_values in self.solver.expand_step(current_index, known_clues,
                                                                     known_letters):
                results.append((known_clues, clue_value, known_letters, letter_values))
        return results

    def convert_state(self, current_index: int, results: Sequence[Result]) -> list[State]:
        """Turns the results of step current_index - 1 into the states that step starts from."""
        if current_index == 0:
            return [({}, {})]
        return [self.solver.extend_state(current_index - 1, known_clues, known_letters,
                                         clue_value, letter_values)
                for known_clues, clue_value, known_letters, letter_values in results]
