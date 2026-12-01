import pytest

from solver import IntervalSolver


def names_of(solver: IntervalSolver) -> list[str]:
    return [equation.name for equation in solver.equations]


def test_names_are_strings_with_or_without_period() -> None:
    solver = IntervalSolver.from_clue_text("1 X+X\n2. X*X\nfoo.  X+1\nbar X-1", [2] * 4, range(1, 10))
    assert names_of(solver) == ["1", "2", "foo", "bar"]


def test_blank_and_comment_lines_are_ignored() -> None:
    text = "\n  \n# a comment\n1. X+X\n   # an indented comment\n\n2. X*X\n"
    solver = IntervalSolver.from_clue_text(text, [2, 2], range(1, 10))
    assert names_of(solver) == ["1", "2"]


def test_equation_text_is_stripped_of_the_name() -> None:
    solver = IntervalSolver.from_clue_text("A.    X+Y   ", [2], range(1, 10))
    assert solver.letters == ["X", "Y"]
    assert solver.equations[0].uses == {"X", "Y"}
    assert solver.equations[0].band == (10, 99)


def test_lengths_must_match_the_number_of_clues() -> None:
    with pytest.raises(ValueError):
        IntervalSolver.from_clue_text("1 X+X\n# ignored\n\n2 X*X", [2], range(1, 10))


@pytest.mark.parametrize("text", ["justaname", "1.", "1.   ", ". X+X"])
def test_a_line_needs_a_name_and_an_equation(text: str) -> None:
    with pytest.raises(ValueError):
        IntervalSolver.from_clue_text(text, [2], range(1, 10))


def test_duplicate_names_are_rejected() -> None:
    with pytest.raises(ValueError):
        IntervalSolver.from_clue_text("a X+X\na. X*X", [2, 2], range(1, 10))


def test_solve_uses_the_names_in_the_trace(capsys: pytest.CaptureFixture[str]) -> None:
    solver = IntervalSolver.from_clue_text("first. X+X\n", [2], range(1, 10))
    solver.solve(debug_propagate=True)
    assert "using clue first" in capsys.readouterr().out


def test_max_debug_depth_hides_deeper_messages(capsys: pytest.CaptureFixture[str]) -> None:
    solver = IntervalSolver.from_clue_text("1 A+B = C\n2 A*B", [1, 1], range(1, 5))
    solver.solve(debug=True, max_debug_depth=0)
    out = capsys.readouterr().out
    assert "branching on" in out
    assert " | " not in out
    solver.solve(debug=True)
    assert " | " in capsys.readouterr().out


def test_debug_does_not_trace_propagate(capsys: pytest.CaptureFixture[str]) -> None:
    solver = IntervalSolver.from_clue_text("first. X+X\n", [2], range(1, 10))
    solver.solve(debug=True)
    assert "examine" not in capsys.readouterr().out


def test_bounds_tighten_the_band_for_only_the_named_clue() -> None:
    solver = IntervalSolver.from_clue_text("a X+X\nb. Y+Y", [2, 2], range(1, 10), {"b": (10, 20)})
    assert [equation.band for equation in solver.equations] == [(10, 99), (10, 20)]


def test_bounds_cannot_loosen_the_length() -> None:
    solver = IntervalSolver.from_clue_text("a X+X", [2], range(1, 10), {"a": (5, 200)})
    assert solver.equations[0].band == (10, 99)


def test_bounds_are_used_when_solving() -> None:
    solver = IntervalSolver.from_clue_text("a X+X", [2], range(1, 10), {"a": (10, 14)})
    assert [values for values, _ in solver.solve()] == [{"X": 5}, {"X": 6}, {"X": 7}]


def test_bounds_with_no_possible_answer_are_rejected() -> None:
    with pytest.raises(ValueError):
        IntervalSolver.from_clue_text("a X+X", [2], range(1, 10), {"a": (100, 200)})


def test_bounds_for_an_unknown_clue_are_rejected() -> None:
    with pytest.raises(ValueError):
        IntervalSolver.from_clue_text("a X+X", [2], range(1, 10), {"b": (10, 20)})


class OrderedSolver(IntervalSolver):
    def ordered_groups(self) -> list[list[str]]:
        return [["a", "b"]]


class FilteringSolver(IntervalSolver):
    def check_solution(self, letters: dict[str, int], answers: list[int]) -> bool:
        return answers[0] < answers[1]


def test_ordered_groups_prune_domains_during_propagation() -> None:
    solver = OrderedSolver.from_clue_text("a X\nb Y", [1, 1], range(1, 10))
    dom: dict[str, list[int]] = {}
    assert solver.propagate(dom, [(c, list(solver.items)) for c in solver.letters])
    assert dom["X"][-1] == 8
    assert dom["Y"][0] == 2


def test_ordered_groups_give_the_same_solutions_as_filtering() -> None:
    text = "a A\nb B+C"
    ordered = OrderedSolver.from_clue_text(text, [1, 1], range(1, 5)).solve()
    filtered = FilteringSolver.from_clue_text(text, [1, 1], range(1, 5)).solve()
    assert sorted(ordered, key=str) == sorted(filtered, key=str)
    assert len(ordered) > 0


def test_ordered_group_with_an_unknown_name_is_rejected() -> None:
    class BadSolver(IntervalSolver):
        def ordered_groups(self) -> list[list[str]]:
            return [["a", "zzz"]]

    with pytest.raises(ValueError):
        BadSolver.from_clue_text("a X\nb Y", [1, 1], range(1, 10))


def test_a_clue_in_two_ordered_groups_is_rejected() -> None:
    class OverlapSolver(IntervalSolver):
        def ordered_groups(self) -> list[list[str]]:
            return [["a", "b"], ["b"]]

    with pytest.raises(ValueError):
        OverlapSolver.from_clue_text("a X\nb Y", [1, 1], range(1, 10))


def solve_with(constraints, text="a X\nb Y", items=range(10, 40)):
    """The solutions of a solver whose clue_constraints() returns the given constraints."""
    class ConstrainedSolver(IntervalSolver):
        def clue_constraints(self):
            return constraints

    return ConstrainedSolver.from_clue_text(text, [2, 2], items).solve()


def test_constraint_limits_the_values() -> None:
    solutions = solve_with([("a", lambda x: x[1] == '5')])
    assert sorted({values["X"] for values, _ in solutions}) == [15, 25, 35]
    assert len(solutions) == 3 * 29      # Y is any other value


def test_constraint_moves_the_ends_of_a_range() -> None:
    class ConstrainedSolver(IntervalSolver):
        def clue_constraints(self):
            return [("a", lambda x: '25' <= x <= '35')]

    solver = ConstrainedSolver.from_clue_text("a X", [2], range(10, 100))
    dom: dict[str, list[int]] = {}
    assert solver.propagate(dom, [("X", list(solver.items))])
    assert (dom["X"][0], dom["X"][-1]) == (25, 35)


def test_several_constraints_on_a_clue_all_apply() -> None:
    solutions = solve_with([("a", lambda x: x[1] == '5'), ("a", lambda x: x[0] != '2')])
    assert sorted({values["X"] for values, _ in solutions}) == [15, 35]


def test_constraint_that_names_an_unknown_clue_is_rejected() -> None:
    with pytest.raises(ValueError):
        solve_with([("zzz", lambda x: True)])


def test_a_clue_with_no_allowed_value_is_rejected() -> None:
    with pytest.raises(ValueError):
        solve_with([("a", lambda x: False)])
