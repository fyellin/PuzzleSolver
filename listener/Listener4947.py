from collections import Counter, defaultdict
from collections.abc import Hashable, Sequence
from functools import cache

from more_itertools import map_reduce

from misc import subscript_digits
from solver import (
    AbstractClueValue,
    Clue,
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

    @cache
    def __repr__(self) -> str:
        base_digits = ''.join(subscript_digits[int(x)] for x in str(self.base))
        return f'{self._text}{base_digits}={self.value}'

    @staticmethod
    def get_all() -> list[MyClueValue]:
        return [MyClueValue(i * i, base)
                for i in range(2, 27) for base in range(2, 18)]


class Listener4947 (DancingLinksSolver):
    @classmethod
    def run(cls):
        solver = cls()
        solver.solve(debug=False, max_debug_depth=100)
        solver.finish_up()

    def __init__(self):
        clues = Clues.clues_from_clue_sizes(ACROSS, DOWN)
        for clue in clues:
            if clue.name in ("13a", "17a", "25a", "27a", "19d", "29d", "30d"):
                clue.generator = self.always_square_generator
            else:
                clue.generator = self.default_generator
        self.all_solutions = defaultdict(set)
        self.all_values = map_reduce(MyClueValue.get_all(), lambda x: (len(x), self.is_always_square(x)), )
        super().__init__(clues)

    def always_square_generator(self, clue):
        return self.all_values[clue.length, True]

    def default_generator(self, clue):
        values = self.all_values[clue.length, False]
        match clue.name:
            case "10a":
                values = [x for x in values if x.base == 5]
            case "12a":
                values = [x for x in values if x.value == 25]
            case "14a":
                values = [x for x in values if x.value == 64]
            case "15a":
                values = [x for x in values if x.value == 576]
            case "26a":
                values = [x for x in values if x.value == 49]
            case "30a":
                values = [x for x in values if x.value == 9]
            case "31a":
                values = [x for x in values if x.base != 10]
            case "17d":
                values = [x for x in values if x[1] in '0149G']
            case "24d":
                values = [x for x in values if x.value != 484]
            case "34d":
                values = [x for x in values if x.value == 256]
        return values

    def get_clue_value_constraints(
            self, clue, value: MyClueValue, optional_constraints) -> Sequence[DLConstraint]:
        result = [*super().get_clue_value_constraints(clue, value, optional_constraints),
                  f"Square={value.value}",
                  f"Base={value.base}",
                  *[f"Digit={digit}" for digit in sorted(set(str(value)))]
                  ]
        return result

    def update_constraints(self, constraints: dict[Hashable, list[DLConstraint]],
                           optional_constraints: set[str],
                           bounds: dict[str, tuple[int, int]]) -> None:
        # Bases 2-8 are used three times.  The others are used 1-3 times
        for i in range(2, 18):
            bounds[f"Base={i}"] = (3, 3) if i <= 8 else (1, 3)
        # Every digit occurs at least once. We can't deal with zeros right now.
        for digit in "0123456789ABCDEFG":
            bounds[f"Digit={digit}"] = (1, len(self.clue_list)) if digit != '0' else (1, 32)
        # Every square is used once or twice.
        for i in range(2, 27):
            bounds[f"Square={i * i}"] = (1, 2)

    def check_raw_solution(self, rows: Sequence[Hashable]) -> bool:
        known_clues: KnownClueDict = {
            row[0]: row[1] for row in rows
            if isinstance(row, tuple) and len(row) == 2 and isinstance(row[0], Clue)
        }
        grid = {location: digit
                for clue, value in known_clues.items()
                for location, digit in zip(clue.locations, value, strict=True)
                }

        assert len(grid) == 81 - 2
        digits = Counter(grid.values())
        return digits['0'] == 16

    def show_solution(self, known_clues: KnownClueDict) -> None:
        grid = {location: digit
                for clue, value in known_clues.items()
                for location, digit in zip(clue.locations, value, strict=True)
                }
        self.all_solutions[frozendict(grid)].add(frozendict(known_clues))

    def finish_up(self):
        clues = sorted(self.clue_list,
                       key=lambda x: (not x.is_across, x.locations[0]))
        for solutions in self.all_solutions.values():
            if len(solutions) == 1: continue
            special_values = {}
            for clue in clues:
                all_values = {solution[clue] for solution in solutions}
                if len(all_values) > 1 and all(self.is_always_square(v) for v in all_values):
                    special_values[clue] = all_values
            assert len(special_values) == 1
            clue, values = next(iter(special_values.items()))
            shading = dict.fromkeys(clue.locations, 'red')
            subtext = ', '.join(sorted(str(value.value) for value in values))
            self.plot_board(next(iter(solutions)), shading=shading, subtext=subtext)

            for clue in clues:
                all_values = sorted({solution[clue] for solution in solutions})
                all_values = ', '.join(repr(v) for v in all_values)
                print(clue.name, all_values)

    @staticmethod
    @cache
    def is_always_square(value: MyClueValue) -> bool:
        text = value._text
        mx = max(int(digit, 36) for digit in text)
        return all(is_square(int(text, base)) for base in range(max(mx + 1, 2), 36))








if __name__ == '__main__':
    Listener4947.run()
