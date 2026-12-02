import pytest

from solver import Clue, EquationSolver, KnownClueDict, KnownLetterDict


class _TinySolver(EquationSolver):
    """A 2x2 grid in which 1a, 1d, 2a, 2d are all two-digit values built from A, B, C."""

    def __init__(self) -> None:
        clues = [
            Clue('1a', True, (0, 0), 2, expression='A*B'),
            Clue('1d', False, (0, 0), 2, expression='A*C'),
            Clue('2a', True, (1, 0), 2, expression='B+C+9'),
        ]
        super().__init__(clues, items=range(2, 10))

    def show_solution(self, known_clues: KnownClueDict, known_letters: KnownLetterDict) -> None:
        pass  # Don't pop up a plot window for every solution


def _solve(mode: str) -> set[tuple[tuple[str, str], ...]]:
    solutions = _TinySolver().solve(show_time=False, mode=mode)
    return {tuple(sorted((clue.name, str(value)) for clue, value in known_clues.items()))
            for known_clues, _ in solutions}


def test_serial_finds_solutions() -> None:
    assert _solve('serial')


@pytest.mark.parametrize('mode', ['pool', 'queue'])
def test_parallel_modes_match_serial(mode: str) -> None:
    assert _solve(mode) == _solve('serial')


def test_unknown_mode() -> None:
    with pytest.raises(ValueError):
        _TinySolver().solve(show_time=False, mode='bogus')
