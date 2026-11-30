from collections import defaultdict
from collections.abc import Callable, Hashable, Sequence
from functools import cache
from typing import override

from more_itertools import map_reduce

from misc import subscript_digits
from solver import (
    AbstractClueValue,
    Clues,
    DancingLinksSolver,
    DLConstraint,
    KnownClueDict,
)
from solver.generators import convert_to_base
from solver.helpers import is_square

ACROSS = "612/121113/252/315/1121211/513/252/311121/216"
DOWN = "261/311112/324/45/333/54/423/211113/162"


class MyClueValue(AbstractClueValue):
    __slots__ = ("value", "base")

    def __init__(self, value, base) -> None:
        self.value = value
        self.base = base
        super().__init__(convert_to_base(self.value, self.base))

    def _key(self) -> tuple[int, int]:
        return self.value, self.base

    def __int__(self) -> int:
        return self.value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, MyClueValue) and self._key() == other._key()

    def __lt__(self, other: object) -> bool:
        return isinstance(other, MyClueValue) and self._key() < other._key()

    def __hash__(self) -> int:
        return hash(self._key())

    def __repr__(self) -> str:
        base_digits = ''.join(subscript_digits[int(x)] for x in str(self.base))
        return f'{self._text}{base_digits}={self.value}'

    @staticmethod
    def get_all() -> list[MyClueValue]:
        return [MyClueValue(i * i, base)
                for i in range(2, 27) for base in range(2, 18)]


ALWAYS_SQUARE_CLUES = frozenset(("13a", "17a", "25a", "27a", "19d", "29d", "30d"))


def _is(value: int) -> Callable[[MyClueValue], bool]:
    return lambda x: x.value == value


# Clues that are not "always square" are restricted by what the clue says.
CLUE_FILTERS: dict[str, Callable[[MyClueValue], bool]] = {
    "10a": lambda x: x.base == 5,
    "12a": _is(25),
    "14a": _is(64),
    "15a": _is(576),
    "26a": _is(49),
    "30a": _is(9),
    "31a": lambda x: x.base != 10,
    "17d": lambda x: x[1] in "0149G",  # Middle digit is square
    "24d": lambda x: x.value != 484,
    "34d": _is(256),
}


class Listener4947 (DancingLinksSolver):
    @classmethod
    def run(cls):
        solver = cls()
        solver.solve(debug=False, max_debug_depth=100)
        solver.finish_up()

    def __init__(self):
        clues = Clues.clues_from_clue_sizes(ACROSS, DOWN)
        for clue in clues:
            clue.generator = self.default_generator
        self.all_solutions = defaultdict(set)
        self.all_values = map_reduce(MyClueValue.get_all(),
                                     lambda x: (len(x), self.is_always_square(x)))
        super().__init__(clues)

    def default_generator(self, clue):
        if clue.name in ALWAYS_SQUARE_CLUES:
            return self.all_values[clue.length, True]
        values = self.all_values[clue.length, False]
        keep = CLUE_FILTERS.get(clue.name)
        return [x for x in values if keep(x)] if keep else values

    def get_clue_value_constraints(
            self, clue, value: MyClueValue, optional_constraints) -> Sequence[DLConstraint]:
        # Zeros are counted per cell (see _add_zero_counting), so no Digit=0 item here.
        result = [*super().get_clue_value_constraints(clue, value, optional_constraints),
                  f"Square={value.value}",
                  f"Base={value.base}",
                  *[f"Digit={digit}" for digit in sorted(set(str(value))) if digit != '0'],
                  *[(self._zero_item(location), 'Z' if digit == '0' else 'N')
                    for location, digit in zip(clue.locations, str(value), strict=True)],
                  ]
        optional_constraints.update(self._zero_item(location) for location in clue.locations)
        return result

    @staticmethod
    def _zero_item(location: tuple[int, int]) -> str:
        row, column = location
        return f"z_r{row}c{column}"

    def update_constraints(self, constraints: dict[Hashable, list[DLConstraint]],
                           optional_constraints: set[str],
                           bounds: dict[str, tuple[int, int]]) -> None:
        # Bases 2-8 are used three times.  The others are used 1-3 times
        for i in range(2, 18):
            bounds[f"Base={i}"] = (3, 3) if i <= 8 else (1, 3)
        # Every digit other than zero occurs at least once.
        for digit in "123456789ABCDEFG":
            bounds[f"Digit={digit}"] = (1, len(self.clue_list))
        # Every square is used once or twice.
        for i in range(2, 27):
            bounds[f"Square={i * i}"] = (1, 2)
        self._add_zero_counting(constraints, bounds)

    def _add_zero_counting(self, constraints: dict[Hashable, list[DLConstraint]],
                           bounds: dict[str, tuple[int, int]]) -> None:
        """Count the zeros in the grid exactly, one cell at a time.

        A row can only cover an item once, so counting zeros per entry would count
        100000 as one zero and a zero in a crossing as two.  Instead each cell must
        choose between a "zero" row and a "nonzero" row.  The color of z_r{r}c{c}
        forces that choice to agree with every entry through the cell, and only the
        zero rows cover the item "#Zero", whose bounds are exactly 16.

        The new primary items start with '#' so the search defers them: with only two
        options each, they would otherwise be chosen before the clues.
        """
        cells = {location for clue in self.clue_list for location in clue.locations}
        for location in sorted(cells):
            if not self.is_start_location(location):
                row, column = location
                cell, zero_item = f"#cell_r{row}c{column}", self._zero_item(location)
                constraints[cell, "nonzero"] = [cell, (zero_item, 'N')]
                constraints[cell, "zero"] = [cell, "#Zero", (zero_item, 'Z')]
        bounds["#Zero"] = (16, 16)

    @override
    def show_solution(self, known_clues: KnownClueDict) -> None:
        grid = {location: digit
                for clue, value in known_clues.items()
                for location, digit in zip(clue.locations, str(value), strict=True)
                }
        self.all_solutions[frozendict(grid)].add(frozendict(known_clues)) # noqa

    def finish_up(self):
        clues = sorted(self.clue_list,
                       key=lambda x: (not x.is_across, x.locations[0]))
        for solutions in self.all_solutions.values():
            if len(solutions) == 1:
                # self.plot_board(next(iter(solutions)), subtext=f'Solutions: {len(solutions)}')
                continue
            special_values = {}
            for clue in clues:
                all_values = {solution[clue] for solution in solutions}
                if len(all_values) > 1 and all(self.is_always_square(v) for v in all_values):
                    special_values[clue] = all_values
            assert len(special_values) == 1
            clue, values = next(iter(special_values.items()))
            shading = dict.fromkeys(clue.locations, 'red')
            subtext = ', '.join(sorted(str(value.value) for value in values))
            self.plot_board(next(iter(solutions)),
                            shading=shading, subtext=f"Values: {subtext}", font_multiplier=.9)

    @staticmethod
    @cache
    def is_always_square(value: MyClueValue) -> bool:
        text = value._text
        mx = max(int(digit, 36) for digit in text)
        return all(is_square(int(text, base)) for base in range(max(mx + 1, 2), 36))


if __name__ == '__main__':
    Listener4947.run()
