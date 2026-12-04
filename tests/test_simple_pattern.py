import itertools
import random
import re

from solver import Clue, EquationSolver, Intersection
from solver.intersection import SIMPLE_REGEXPS, SimplePattern


class _GridSolver(EquationSolver):
    """1a crosses 1d and 2d at its first and third squares; 2d starts in the middle of 1a."""

    def __init__(self) -> None:
        self.one_across = Clue('1a', True, (0, 0), 4, expression='A')
        self.one_down = Clue('1d', False, (0, 0), 3, expression='B')
        self.two_down = Clue('2d', False, (0, 2), 3, expression='C')
        super().__init__([self.one_across, self.one_down, self.two_down], items=range(1, 5))

    def get_allowed_regexp(self, location) -> str:
        return '[1-9]' if location in {(0, 0), (0, 2)} else '.'


def test_matches_regexp_for_random_patterns() -> None:
    rng = random.Random(1)
    for _ in range(300):
        length = rng.randint(1, 6)
        nonzero_all = [i for i in range(length) if rng.random() < .4]
        fixed = [(i, str(rng.randint(0, 9))) for i in range(length) if rng.random() < .4]
        fixed_indexes = {i for i, _ in fixed}
        nonzero = [i for i in nonzero_all if i not in fixed_indexes]
        pattern = SimplePattern(length, fixed, nonzero)
        regexp = re.compile(pattern.pattern)
        for _ in range(100):
            text = ''.join(rng.choice('0123456789') for _ in range(rng.randint(0, 7)))
            assert bool(pattern.fullmatch(text)) == bool(regexp.fullmatch(text)), (pattern.pattern, text)


def test_forced_zero_is_allowed_where_one_to_nine_was() -> None:
    assert SimplePattern(3, [(0, '0')], []).fullmatch('012')
    assert not SimplePattern(3, [], [0]).fullmatch('012')


def test_generator_matches_regexp_generator(monkeypatch) -> None:
    solver = _GridSolver()
    across, down, down2 = solver.one_across, solver.one_down, solver.two_down
    intersections = [Intersection(across, 0, down, 0), Intersection(across, 2, down2, 0)]
    pattern_list = [solver.get_allowed_regexp(location) for location in across.locations]
    assert SIMPLE_REGEXPS.issuperset(pattern_list)
    simple = Intersection.make_pattern_generator(across, intersections, solver)

    # Force the regular-expression code path to compare against it.
    monkeypatch.setattr('solver.intersection.SIMPLE_REGEXPS', frozenset())
    regexp = Intersection.make_pattern_generator(across, intersections, solver)

    values = ['123', '507', '900', '020']
    for first, third in itertools.product(values, repeat=2):
        known = {down: first, down2: third}
        simple_pattern, regexp_pattern = simple(known), regexp(known)
        assert isinstance(simple_pattern, SimplePattern)
        assert simple_pattern.pattern == regexp_pattern.pattern
        for text in (''.join(digits) for digits in itertools.product('0159', repeat=4)):
            assert bool(simple_pattern.fullmatch(text)) == bool(regexp_pattern.fullmatch(text))


def test_not_zero_spelling_is_also_simple() -> None:
    solver = _GridSolver()
    solver.get_allowed_regexp = lambda location: '[^0]' if location == (0, 0) else '.'
    pattern = Intersection.make_pattern_generator(solver.one_across, [], solver)({})
    assert isinstance(pattern, SimplePattern)
    assert pattern.fullmatch('1234') and not pattern.fullmatch('0234')


def test_no_intersections_and_other_regexps() -> None:
    solver = _GridSolver()
    simple = Intersection.make_pattern_generator(solver.one_down, [], solver)({})
    assert isinstance(simple, SimplePattern)
    assert simple.fullmatch('123') and not simple.fullmatch('023') and not simple.fullmatch('1234')

    solver.get_allowed_regexp = lambda _location: '[17]'
    other = Intersection.make_pattern_generator(solver.one_down, [], solver)({})
    assert isinstance(other, re.Pattern)
