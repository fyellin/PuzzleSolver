import itertools
from collections.abc import Mapping, Sequence
from typing import Unpack

from solver import Clues, DancingLinksSolver, DrawGridKwargs, IntervalSolver

ACROSS_LENGTHS = "5/221/5/32/5/221/5"
DOWN_LENGTHS = "7/11311/313/11311/7"

# TODO: Clue 13 originally read "(A+S+E+V+E)/R(-Y+B-O+D)Y".  The parser binds juxtaposition
#   tighter than "/", so it parses as (A+S+E+V+E)/(R(-Y+B-O+D)Y).  The puzzle intends
#   ((A+S+E+V+E)/R)*(-Y+B-O+D)*Y, so I added explicit "*" below.  Fix this in the parser
#   (equation_parser.py) and restore the original string.
CLUES = """
1  IF-E-E-L-F+I!N+E = I+WI+LL+AL-W/A-Y+S-LO+V/E+Y-O+U
2  A!NS-W+(E/R)*(M/E)
3  C-AN+W+E+F+I+X/(I!T) = -I-H^A+VE-A-D-RE+A+M
4  S+E-A-S+O-N-S-I-N+T-H+E+SU/N = D+O+N+T-Y+O-U+W+AN-T-M/E
5  R+ET+U/R-N+(T/O)S+E-N+D/E+R = O-N+L+Y+Y-O+U
6  R+EET-P-E+T-I-T-E
7  ST^A+Y^A-N-O+T(H-E/R)+D/A+Y
8  -HE-L-L-O+G+OO+D-B-Y+E = L-E+T!/S+H^A-V-E+AN-O+T-H+E-R-P(A+R)+TY
9  A+M-O+M/E+N!+T+L+I+K+E-TH/I-S = (I+T)S-ON/L+YM-AK/E-B+E-L/I-E-V+E
10 (L+I!)L+Y+TH-E+PI+N+K = A-L-W-A-YS+ONMY-M^I+N+D
11 C+H!/R-I^S+TM+A^S-A+L-(P+H)/A+(B+E)T
12 B-O-(H/E)M-I^A+N!R!-H-APSO-D+Y
13 M(-E/R+RY-X)M+(A+S+E+V+E)/R*(-Y+B-O+D)*Y = GR!(E+E+N)-(G-R)EE-N-(G+R)A+S-S+O+F-(H-O+M)E
14 DOT+(H+E)YK+N+OW+IT-S+CH+R+I-S+TM+AS!
15 -WHE+NAC/H-I-L+D^IS+BO-RN-(SO-L-E!A-D+O)
16 MUL+LO+F+KI+N+T!Y+R^E = HE^(AI)-N-T+H!-(E^A+V)/Y+HESMY-BR^(O/T)+H+E+R
"""

class Magpie288(DancingLinksSolver):
    @classmethod
    def run(cls):
        solver = cls()
        solver.solve()

    def __init__(self):
        clues = Clues.clues_from_clue_sizes(ACROSS_LENGTHS, DOWN_LENGTHS)
        super().__init__(clues)

    class MyIntervalSolver(IntervalSolver):
        def check_solution(self, letters: Mapping[str, int], answers: Sequence[int]) -> bool:
            return all(a < b for a, b in itertools.pairwise(answers))

    def solve(self, *, show_time: bool = True, debug: bool = False,
              max_debug_depth: int | None = None) -> int:
        answer_lengths = sorted(clue.length for clue in self.clue_list)
        interval_solver = self.MyIntervalSolver.from_clue_text(CLUES, answer_lengths, range(2, 51))
        solutions = interval_solver.solve(debug=False)
        assert len(solutions) == 1
        _variables, values = solutions[0]
        print(values)
        # entries = [str(x) for x in values]
        # for clue in self.clue_list:
        #     clue.generator = lambda x: entries
        # super().solve(show_time=show_time, debug=debug, max_debug_depth=max_debug_depth)

    def draw_grid(self, **args: Unpack[DrawGridKwargs]) -> None:
        # There are no grid numbers
        args['location_to_clue_numbers'] = {}
        # Shade the squares using the same shade as in the puzzle.
        shaded_squares = [(3, i) for i in range(1, 6)] + [(i, 3) for i in range(1, 8)]
        args['shading'] = dict.fromkeys(shaded_squares, '#FBCBBB')
        super().draw_grid(**args)

if __name__ == "__main__":
    Magpie288.run()
