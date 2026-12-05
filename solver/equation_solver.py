import itertools
import multiprocessing
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from operator import itemgetter
from typing import Any, Literal, NamedTuple, Unpack

from .base_solver import BaseSolver, KnownClueDict
from .clue import Clue
from .clue_types import ClueValue, Letter, Location
from .draw_grid import DrawGridKwargs
from .evaluator import Evaluator
from .intersection import Intersection, PatternLike
from .queue_runner import DEFAULT_TASK_QUEUE_SIZE, run_queue

type KnownLetterDict = dict[Letter, int]
type SolveMode = Literal['serial', 'pool', 'queue']
# A way of carrying out one solving step: the clue's value and the values of its new letters
type Candidate = tuple[ClueValue, Sequence[int]]


@dataclass
class ClueInfo:
    clue: Clue
    evaluator: Evaluator
    unbound_letters: set[Letter]
    intersections: list[Intersection]
    known_locations: set[Location]
    clue_type: Literal['Unclued'] | None = None


class SolvingStep(NamedTuple):
    clue: Clue  # The clue we are solving
    evaluator: Evaluator
    letters: Sequence[Letter]  # The letters we are assigning a value in this step
    pattern_maker: Callable[[KnownClueDict], PatternLike]  # a pattern maker
    constraints: Sequence[Callable[[KnownClueDict], bool]]


# The solver used by the current pool worker process; see _pool_initializer.
_pool_solver: 'EquationSolver | None' = None


def _pool_initializer(solver_type: 'type[EquationSolver]') -> None:
    """Builds this worker's solver once, rather than once per task."""
    global _pool_solver
    _pool_solver = solver_type()
    _pool_solver.prepare_to_solve(debug=False, max_debug_depth=-1)


def _pool_task(task: tuple[int, int, KnownClueDict, KnownLetterDict]
               ) -> tuple[int, list[tuple[KnownClueDict, KnownLetterDict]]]:
    task_id, index, known_clues, known_letters = task
    assert _pool_solver is not None
    return task_id, _pool_solver._solve_subtree(index, known_clues, known_letters)


class EquationSolver(BaseSolver):
    _step_count: int
    _solutions: list[tuple[KnownClueDict, KnownLetterDict]]
    _solving_order: Sequence[SolvingStep]
    _items: Sequence[int]
    _all_constraints: list[tuple[tuple[Clue, ...], Callable[[KnownClueDict], bool]]]
    _debug: bool
    _max_debug_depth: int

    def __init__(self, clue_list: Sequence[Clue], *, items: Iterable[int] = (), **args: Any
                 ) -> None:
        super().__init__(clue_list, **args)
        self._items = tuple(items)
        self._all_constraints = []
        Clue.set_pickle_solver(self)

    def add_constraint(self, clues: Sequence[Clue | str], predicate: Callable[..., bool], *,
                       name: str | None = None) -> None:
        if isinstance(clues, str):
            clues = clues.split()
        assert len(clues) >= 1
        actual_clues = tuple(clue if isinstance(clue, Clue) else self.clue_named(clue)
                             for clue in clues)
        if not name:
            name = '_'.join(clue.name for clue in actual_clues)

        getter = itemgetter(*actual_clues)  # returns a tuple, unless there is only one clue
        if len(actual_clues) == 1:
            def check_relationship(known_clues: KnownClueDict) -> bool:
                return predicate(getter(known_clues))
        else:
            def check_relationship(known_clues: KnownClueDict) -> bool:
                return predicate(*getter(known_clues))

        check_relationship.__name__ = name

        self._all_constraints.append((actual_clues, check_relationship))

    def solve(self, *, show_time: bool = True, debug: bool = False,
              max_debug_depth: int = 1000, mode: SolveMode = 'serial',
              task_queue_size: int = DEFAULT_TASK_QUEUE_SIZE, profile: bool = False):
        """
        Returns the list of (known_clues, known_letters) solutions.  The mode selects how
        the search is run:
          'serial' - a single recursive search in this process.
          'pool'   - solve serially down to the first step with several candidates, then
                     hand each candidate's subtree to a multiprocessing.Pool.
          'queue'  - workers on every CPU share a task queue and split work at any depth.
                     This balances better when the first branching is small or uneven.
        task_queue_size and profile are only used by the 'queue' mode.
        """
        time1 = datetime.now()
        self.prepare_to_solve(debug=debug, max_debug_depth=max_debug_depth)
        time2 = datetime.now()
        match mode:
            case 'serial':
                self._solve(0, {}, {})
            case 'pool':
                self._solve_pool()
            case 'queue':
                self._solve_queue(task_queue_size, profile)
            case _:
                raise ValueError(f'Unknown solve mode: {mode!r}')
        time3 = datetime.now()
        if show_time:
            print(f'Solutions {len(self._solutions)}; steps: {self._step_count}; '
                  f'Setup: {time2 - time1}; Execution: {time3 - time2}; Total: {time3 - time1}')
        return self._solutions

    @property
    def solving_order(self) -> Sequence[SolvingStep]:
        return self._solving_order

    def prepare_to_solve(self, *, debug: bool, max_debug_depth: int) -> None:
        """Resets the search state and computes the solving order."""
        self._step_count = 0
        self._solutions = []
        self._debug = debug
        self._max_debug_depth = max_debug_depth if debug else -1
        self._solving_order = self._get_solving_order()

    def expand_step(self, index: int, known_clues: KnownClueDict, known_letters: KnownLetterDict
                    ) -> Iterator[Candidate]:
        """
        Yields (clue_value, letter_values) for each legal way to carry out step "index" of the
        solving order.  While a candidate is yielded, known_clues and known_letters have been
        updated to include it, so the caller can recurse on them directly.  When the generator
        finishes, they have been restored to their original contents.
        """
        clue, evaluator, clue_letters, pattern_maker, constraints = self._solving_order[index]
        twin_value = known_clues.get(clue, None)  # None if not a twin, twin's value if it is.
        evaluate = evaluator.call
        pattern = pattern_maker(known_clues)
        # The dictionary holds exactly these values for the whole loop, other than the clue we
        # are filling in.  A set is much faster than scanning known_clues.values() every time.
        used_values = None if self._allow_duplicates else set(known_clues.values())
        # Most steps bind 0 or 1 new letters, so avoid building a zip for those.
        letter_count = len(clue_letters)
        if letter_count == 1:
            letter, = clue_letters
        show = index <= self._max_debug_depth
        indent = ' | ' * index
        if show:
            print(f'{indent} {clue.name} letters={clue_letters} pattern="{pattern.pattern}"')
        try:
            for letter_values in self.get_letter_values(known_letters, clue_letters):
                self._step_count += 1
                if letter_count == 1:
                    known_letters[letter] = letter_values[0]
                elif letter_count:
                    known_letters.update(zip(clue_letters, letter_values, strict=True))
                clue_values = evaluate(known_letters)
                if twin_value:
                    if twin_value in clue_values:
                        if show:
                            print(f'{indent} {clue.name} TWIN {clue_letters} {letter_values} '
                                  f'{twin_value} ({clue.length}): -->')
                        yield twin_value, letter_values
                    continue
                for clue_value in clue_values:
                    if not (clue_value and pattern.fullmatch(str(clue_value))):
                        continue
                    if used_values is not None and clue_value in used_values:
                        continue
                    known_clues[clue] = clue_value
                    bad_constraint = None
                    for constraint in constraints:
                        if not constraint(known_clues):
                            bad_constraint = constraint
                            break
                    if show:
                        failure = f' X {bad_constraint.__name__}' if bad_constraint else ''
                        print(f'{indent} {clue.name} {"".join(clue_letters)} {letter_values} '
                              f'{clue_value} ({clue.length}): -->{failure}')
                    if not bad_constraint:
                        yield clue_value, letter_values
        finally:
            for letter in clue_letters:
                known_letters.pop(letter, None)
            if not twin_value:
                known_clues.pop(clue, None)

    def extend_state(self, index: int, known_clues: KnownClueDict, known_letters: KnownLetterDict,
                     clue_value: ClueValue, letter_values: Sequence[int]
                     ) -> tuple[KnownClueDict, KnownLetterDict]:
        """Returns copies of the two dictionaries updated with a candidate for step "index"."""
        clue, _, clue_letters, _, _ = self._solving_order[index]
        return (known_clues | {clue: clue_value},
                known_letters | dict(zip(clue_letters, letter_values, strict=True)))

    def _solve(self, index: int, known_clues: KnownClueDict, known_letters: KnownLetterDict
               ) -> None:
        if index == len(self._solving_order):
            if self.check_solution(known_clues, known_letters):
                self.show_solution(known_clues, known_letters)
                self._solutions.append((known_clues.copy(), known_letters.copy()))
            return
        for _ in self.expand_step(index, known_clues, known_letters):
            self._solve(index + 1, known_clues, known_letters)

    def _solve_pool(self) -> None:
        known_clues: KnownClueDict = {}
        known_letters: KnownLetterDict = {}
        index = 0
        candidates: list[Candidate] = []
        # Follow the forced steps until we reach one that has several candidates.
        while index < len(self._solving_order):
            candidates = list(self.expand_step(index, known_clues, known_letters))
            if len(candidates) != 1:
                break
            known_clues, known_letters = self.extend_state(index, known_clues, known_letters,
                                                           *candidates[0])
            index += 1
        if index == len(self._solving_order):
            self._solve(index, known_clues, known_letters)
        elif candidates:
            self._solve_candidates_in_pool(index, candidates, known_clues, known_letters)

    def _solve_candidates_in_pool(self, index: int, candidates: Sequence[Candidate],
                                  known_clues: KnownClueDict, known_letters: KnownLetterDict
                                  ) -> None:
        clue, _, clue_letters, _, _ = self._solving_order[index]
        tasks = [(task_id, index + 1, *self.extend_state(index, known_clues, known_letters,
                                                         *candidate))
                 for task_id, candidate in enumerate(candidates)]
        print(f'There are {len(tasks)} processes')
        seen = set(range(len(tasks)))
        max_id = 0
        with multiprocessing.Pool(initializer=_pool_initializer, initargs=(type(self),)) as pool:
            for task_id, solutions in pool.imap_unordered(_pool_task, tasks):
                seen.remove(task_id)
                max_id = max(max_id, task_id)
                clue_value, letter_values = candidates[task_id]
                unfinished_letters = [candidates[i][1] for i in sorted(seen) if i < max_id]
                print(f'{task_id} {clue.name} {"".join(clue_letters)} '
                      f'{letter_values} {clue_value} ({clue.length}): --> '
                      f'{len(solutions)} {unfinished_letters} {len(seen)}')
                self._solutions.extend(solutions)

    def _solve_subtree(self, index: int, known_clues: KnownClueDict,
                       known_letters: KnownLetterDict) -> list[tuple[KnownClueDict, KnownLetterDict]]:
        """Runs in a pool worker: solves everything from step "index" on."""
        self._solutions = []
        self._solve(index, known_clues, known_letters)
        return list(self._solutions)

    def _solve_queue(self, task_queue_size: int, profile: bool) -> None:
        for known_clues, known_letters in run_queue(type(self), task_queue_size=task_queue_size,
                                                    profile=profile):
            self.show_solution(known_clues, known_letters)
            self._solutions.append((known_clues, known_letters))

    def _get_solving_order(self) -> Sequence[SolvingStep]:
        """Figures out the best order to solve the various clues."""
        result: list[SolvingStep] = []
        # The number of times each letter appears
        letter_count = Counter(letter for clue in self._clue_list
                               for evaluator in clue.evaluators
                               for letter in evaluator.vars)
        not_yet_ordered: dict[Evaluator, ClueInfo] = {
            evaluator: ClueInfo(clue, evaluator, set(evaluator.vars), [], set())
            for clue in self._clue_list for evaluator in clue.evaluators
        }
        constraints = [(checker, set(clues)) for clues, checker in self._all_constraints]
        # Constraints on fewer clues are cheaper and tend to reject more, so check them first.
        constraint_clue_count = {checker: len(clues) for checker, clues in constraints}

        # We want to look at clues that have a constraint, even if they have no clues. We
        # create a fake evaluator that just returns the list of possible values.
        seen_clues = {clue_info.clue for clue_info in not_yet_ordered.values()}
        constraint_clues = {clue for _, clues in constraints for clue in clues}
        for clue in constraint_clues - seen_clues:
            length = clue.length

            def my_wrapper(_evaluator, _vars, length=length):
                return (str(x) for x in range(10 ** (length - 1), 10 ** length))
            evaluator = Evaluator(my_wrapper, None, "", ())
            not_yet_ordered[evaluator] = ClueInfo(clue, evaluator, set(), [], set(), "Unclued")

        def grading_function(evaluator: Evaluator) -> Sequence[float]:
            clue_info = not_yet_ordered[evaluator]
            if clue_info.clue_type == "Unclued":
                # If all letters have been checked, take it immediately. Otherwise, wait until the
                # end. Perhaps if there are constraints for which this is the only missing clue,
                # it might be worthwhile to look at this, but we'll worry about that later.
                fully_known = clue_info.known_locations == clue_info.clue.length
                priority = 1_000_000_000 if fully_known else -1_000_000_000
                return clue_info.clue.priority, priority
            letters = frozenset(clue_info.unbound_letters)
            clue_length = clue_info.clue.length
            return (clue_info.clue.priority,
                    -len(letters),
                    len(clue_info.known_locations) / clue_length, clue_length,
                    unbound_letters_to_clue_count[letters],
                    unbound_letters_to_letter_count[letters])

        while not_yet_ordered:
            unbound_letters_to_clue_count = Counter(frozenset(clueinfo.unbound_letters)
                                                    for clueinfo in not_yet_ordered.values())
            unbound_letters_to_letter_count = {
                letters: sum(letter_count[letter] for letter in letters)
                for letters in unbound_letters_to_clue_count
            }

            # For each set of not-yet-bound letters, determine the total number of letters
            # in those clues
            evaluator = max(not_yet_ordered, key=grading_function)
            clue_info = not_yet_ordered.pop(evaluator)
            clue = clue_info.clue
            pattern = self.make_pattern_generator(clue, clue_info.intersections)
            for _, clues in constraints:
                clues.discard(clue)
            # Pull out the constraints for which we've now got solutions to all of its clues
            done_constraints = [checker for checker, clues in constraints if not clues]
            done_constraints.sort(key=constraint_clue_count.__getitem__)  # stable
            constraints = [(checker, clues) for checker, clues in constraints if clues]
            result.append(SolvingStep(clue, clue_info.evaluator,
                                      tuple(sorted(clue_info.unbound_letters)),
                                      pattern, done_constraints))
            for other_clue_info in not_yet_ordered.values():
                # Update the remaining not_yet_ordered clues, indicating more known letters
                # and updated intersections
                other_clue_info.unbound_letters.difference_update(clue_info.unbound_letters)
                # What intersections does clue create with this new clue?
                new_intersections = Intersection.get_intersections(other_clue_info.clue, clue)
                other_clue_info.intersections.extend(new_intersections)
                other_clue_info.known_locations.update(intersection.get_location()
                                                       for intersection in new_intersections)
        # assert not constraints
        if self._debug:
            for item in result:
                print(item.clue, item.letters)
        return tuple(result)

    def make_pattern_generator(self, clue: Clue, intersections: Sequence[Intersection]) -> \
            Callable[[KnownClueDict], PatternLike]:
        """
        This method takes a clue and the intersections of this clue with other clues whose values are already
        known when we assign a value to this clue.  It returns a function.

        That returned function, when passed a dictionary containing those clues and their actual values, returns a
        regular expression.  This regular expression should be used to determine if a potential value for "clue" is
        legal using pattern.fullmatch(value).  The value should only fully match the pattern if:
           (1) it is the right length,
           (2) it has the right value in the locations specified by the intersections,
           (3) it has a legal value in the locations that are not specified by the intersections, as specified by
                solver.get_allowed_regp()
        Typically, condition #3 is used to prevent a zero from appearing in a location that is the start of a clue.

        By default, we just call Intersection.make_pattern_generator().  But some implementations may override this.
        """
        return Intersection.make_pattern_generator(clue, intersections, self)

    def get_letter_values(self, known_letters: KnownLetterDict, letters: Sequence[str]) -> Iterable[Sequence[int]]:
        """
        Returns the values that can be assigned to the next "count" variables.  We know that we have already assigned
        values to the variables indicated in known_letters.
        """
        # This returns the iterator itself, rather than being a generator that yields from it,
        # because it is resumed once for every value tried.
        count = len(letters)
        if count == 0:
            return [()]
        known_letters = set(known_letters.values())
        unused_values = [i for i in self._items if i not in known_letters]
        return itertools.permutations(unused_values, count)

    def get_letter_values_with_duplicates(self, known_letters: KnownLetterDict, count: int, max_per_item: int) -> \
            Iterable[Sequence[int]]:
        if count == 0:
            yield ()
            return
        current_letter_values = tuple(known_letters.values())
        for next_letter_values in itertools.product(self._items, repeat=count):
            if all(current_letter_values.count(value) + next_letter_values.count(value) <= max_per_item
                   for value in next_letter_values):
                yield next_letter_values

    # noinspection PyMethodMayBeStatic
    def check_solution(self, _known_clues: KnownClueDict, _known_letters: KnownLetterDict) -> bool:
        """
        Called when we have a tentative solution.  You should override this method if additional checking
        is required.
        """
        return True

    # noinspection PyMethodMayBeStatic
    def show_solution(self, known_clues: KnownClueDict, known_letters: KnownLetterDict,
                      **more_args: Unpack[DrawGridKwargs],) -> None:
        self.show_letter_values(known_letters)
        self.plot_board(known_clues, known_letters=known_letters, **more_args)

    def show_letter_values(self, known_letters: KnownLetterDict) -> None:
        max_length = max(len(str(i)) for i in known_letters.values())
        print()
        pairs = list(known_letters.items())
        pairs.sort()
        print(' '.join(f'{letter:<{max_length}}' for letter, _ in pairs))
        print(' '.join(f'{value:<{max_length}}' for _, value in pairs))
        print()
        pairs.sort(key=itemgetter(1))
        print(' '.join(f'{letter:<{max_length}}' for letter, _ in pairs))
        print(' '.join(f'{value:<{max_length}}' for _, value in pairs))
