import re
from collections.abc import Callable, Sequence
from typing import NamedTuple, Protocol

from .base_solver import BaseSolver, KnownClueDict
from .clue import Clue
from .clue_types import ClueValue, Location


class PatternLike(Protocol):
    """What the solver needs from a pattern: fullmatch() for its truthiness, and pattern for debugging."""
    @property
    def pattern(self) -> str: ...

    def fullmatch(self, text: str) -> bool | re.Match[str] | None: ...


class SimplePattern(PatternLike):
    """
    A faster stand-in for re.Pattern when a clue's pattern is nothing but "." and "[1-9]" (or "[^0]"),
    with some positions forced to a particular digit by intersections.  It assumes that the text being
    matched consists only of digits, so that "[1-9]" and "[^0]" are both the same as "not 0".
    """
    __slots__ = ('length', 'fixed', 'nonzero')

    def __init__(self, length: int, fixed: Sequence[tuple[int, str]], nonzero: Sequence[int]) -> None:
        self.length = length
        self.fixed = fixed  # (index, digit) pairs that intersections force
        self.nonzero = nonzero  # indexes that may not be '0'.  Never includes an index of fixed.

    def fullmatch(self, text: str) -> bool:
        if len(text) != self.length:
            return False
        for index, digit in self.fixed:
            if text[index] != digit:
                return False
        for index in self.nonzero:
            if text[index] == '0':
                return False
        return True

    @property
    def pattern(self) -> str:
        chars = ['.'] * self.length
        for index in self.nonzero:
            chars[index] = '[1-9]'
        for index, digit in self.fixed:
            chars[index] = digit
        return ''.join(chars)


# The only regular expressions that SimplePattern knows how to replace
SIMPLE_REGEXPS = frozenset({'.', '[1-9]', '[^0]'})


class Intersection(NamedTuple):
    this_clue: Clue
    this_index: int
    other_clue: Clue
    other_index: int

    def get_location(self) -> Location:
        """Returns the location of this intersection"""
        return self.this_clue.locations[self.this_index]

    @staticmethod
    def get_intersections(this: Clue, other: Clue) -> Sequence[Intersection]:
        """
        Returns the intersection(s) of the two clue arguments.  The resulting intersection(s)
        all have the first argument as "this_clue" and the second argument as "other_clue".
        For some non-rectangular grids, there can be multiple intersections between two clues,
        so this function returns a list.
        """
        clashes = this.location_set.intersection(other.location_set)
        return tuple(Intersection(this, this.locations.index(clash),
                                  other, other.locations.index(clash))
                     for clash in clashes)

    def values_match(self, this_value: ClueValue, other_value: ClueValue) -> bool:
        """
        Returns true if setting the this_clue and other_clue to this_value and other_value
        gives identical letters for both.
        """
        return this_value[self.this_index] == other_value[self.other_index]

    @staticmethod
    def make_pattern_generator(clue: Clue, intersections: Sequence[Intersection], solver: BaseSolver) -> \
            Callable[[KnownClueDict], PatternLike]:
        """
        This method takes a clue and the intersections of this clue with other clues whose values
        are already known when we assign a value to this clue.  It returns a function.

        That returned function, when passed a dictionary containing those clues and their actual
        values, returns a regular expression.  This regular expression should be used to determine
        if a potential value for "clue" is legal using pattern.fullmatch(value).  The value should
        only fully match the pattern if:
           (1) it is the right length,
           (2) it has the right value in the locations specified by the intersections,
           (3) it has a legal value in the locations that are not specified by the intersections,
               as specified by solver.get_allowed_regexp().  [I.e. a zero cannot appear in a
               location that is the start of another clue.]
        """
        pattern_list = [solver.get_allowed_regexp(location) for location in clue.locations]

        if SIMPLE_REGEXPS.issuperset(pattern_list):
            return Intersection._make_simple_generator(clue, intersections, pattern_list)

        if not intersections:
            # There are no intersections.  We just return a function that generates our pattern.
            pattern = re.compile(''.join(pattern_list))
            return lambda _: pattern

        assert all(intersection.this_clue == clue for intersection in intersections)

        # {0}, {1}, etc. represent the order the items appear in the "intersections" argument,
        # not necessarily the order that they appear in the pattern. "format" can deal.
        seen_list: list[Intersection | None] = [None] * clue.length
        for i, intersection in enumerate(intersections):
            square_seen_already = seen_list[intersection.this_index]
            if not square_seen_already:
                pattern_list[intersection.this_index] = f'{{{i}:s}}'
                seen_list[intersection.this_index] = intersection

        pattern_format = ''.join(pattern_list)

        def getter(known_clues: KnownClueDict) -> re.Pattern[str]:
            args = (known_clues[x.other_clue][x.other_index] for x in intersections)
            regexp = pattern_format.format(*args)
            return re.compile(regexp)

        return getter

    @staticmethod
    def _make_simple_generator(clue: Clue, intersections: Sequence[Intersection],
                               pattern_list: Sequence[str]) -> Callable[[KnownClueDict], PatternLike]:
        """The same contract as make_pattern_generator(), when pattern_list only has simple entries."""
        assert all(intersection.this_clue == clue for intersection in intersections)
        # As with the regular expression, only the first intersection at an index counts.
        first_at_index: dict[int, Intersection] = {}
        for intersection in intersections:
            first_at_index.setdefault(intersection.this_index, intersection)
        sources = tuple((index, x.other_clue, x.other_index) for index, x in first_at_index.items())
        # A forced digit replaces "not 0" at its index, so a forced '0' is allowed.
        nonzero = tuple(i for i, regexp in enumerate(pattern_list)
                        if regexp != '.' and i not in first_at_index)
        length = clue.length

        if not sources:
            pattern = SimplePattern(length, (), nonzero)
            return lambda _: pattern

        def getter(known_clues: KnownClueDict) -> SimplePattern:
            fixed = tuple((index, known_clues[other_clue][other_index])
                          for index, other_clue, other_index in sources)
            return SimplePattern(length, fixed, nonzero)

        return getter

    def __repr__(self) -> str:
        return (f'<{self.this_clue.name}[{self.this_index}]='
                f'{self.other_clue.name}[{self.other_index}] @ {self.get_location()}>')
