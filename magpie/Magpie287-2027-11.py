import itertools
from collections.abc import Sequence
from typing import Unpack

from more_itertools.recipes import is_prime

from solver import (
    Clues,
    DrawGridKwargs,
    EquationSolver,
    KnownClueDict,
    KnownLetterDict,
)

ACROSS_LENGTHS = "25/322/412/11311/214/223/52"
DOWN_LENGTHS = "214/52/16/232/61/25/412"

ACROSS = """
 1  F − E                    (2)
 3  B^3                      (5)
 8  D + (E − C)A             (3)
10  E + E − D                (2)
11  F − E + D − A            (2)
12  (F + F)D + D − F/F       (4)
14  B + B                    (2)
16  E + F − D                (3)
17  A                        (2)
18  CA − E − C               (4)
19  E + E − C                (2)
21  F − B                    (2)
23  A + B + E + E            (3)
25  D^3                      (5)
26  A + F − B                (2)
"""

DOWN = """
 1  C + C − E                (2)
 2  A^3                      (5)
 4  F − E + C + C            (2)
 5  E^3                      (6)
 6  F − E − F/F              (2)
 7  (E + E)(D + B) − DC      (4)
 9  F^3                      (6)
13  (E + C)(C − B) − C       (3)
14  C^3                      (5)
15  E(E + C) − F − E         (4)
20  E − C + D − B            (2)
22  D + D − E                (2)
24  A + B + E − D            (2)
"""


class Magpie287(EquationSolver):
    @classmethod
    def run(cls):
        solver = cls()
        # solver.plot_board()
        solver.verify_is_180_symmetric()
        solver.solve()

    def __init__(self) -> None:
        clues = self.get_clues()
        super().__init__(clues, items=range(22, 100))
        temp = [(clue.expression[0], clue) for clue in clues if clue.expression.endswith("^3")]
        temp.sort()
        for (_, clue1), (_, clue2) in itertools.pairwise(temp):
            assert clue1.length <= clue2.length
            if clue1.length == clue2.length:
                self.add_constraint((clue1, clue2), lambda x, y: int(x) < int(y))

    def get_clues(self):
        return Clues.create_from_text2(ACROSS, DOWN, ACROSS_LENGTHS, DOWN_LENGTHS, has_length=True)

    def draw_grid(self, **args: Unpack[DrawGridKwargs]) -> None:
        super().draw_grid(**args)
        if mapper := args.get('mapper'):
            grid = args['location_to_entry']
            grid = {key: str(mapper[int(value)]) for key, value in grid.items()}
            args['location_to_entry'] = grid
            super().draw_grid(**args)

    def show_solution(self, known_clues: KnownClueDict, known_letters: KnownLetterDict,
                      **more_args: Unpack[DrawGridKwargs],) -> None:
        values = [int(value) for clue, value in known_clues.items()
                  if 3 <= clue.length <= 4]
        mapper = get_mapping(values)
        mapper = [mapper[i] for i in range(10)]
        super().show_solution(known_clues, known_letters, mapper=mapper, **more_args)


DEFAULT_VALUES = (7334, 1351, 7399, 9489, 401, 895, 104, 209)


def get_mapping(values: Sequence[int] = DEFAULT_VALUES):
    map1 = [{6: 0}]
    map2 = [dict(zip((1, 4, 5, 9), values, strict=True))
            for values in itertools.permutations((1, 3, 7, 9))]
    map3 = [dict(zip((0, 2, 3, 7, 8), values, strict=True))
            for values in itertools.permutations((2, 4, 5, 6, 8))]

    map2 = [d for d in map2 if not any(x == y for x, y in d.items())]
    map3 = [d for d in map3 if not any(x == y for x, y in d.items())]

    all_maps = [a | b | c for a, b, c in itertools.product(map1, map2, map3)]
    for value in values:
        digits = [int(x) for x in str(value)]
        next_maps = []
        for map in all_maps:
            digits2 = [map[x] for x in digits]
            value2 = int(''.join(str(x) for x in digits2))
            if is_prime(value2):
                next_maps.append(map)
        all_maps = next_maps
    result, = all_maps
    return result


if __name__ == '__main__':
    Magpie287.run()
