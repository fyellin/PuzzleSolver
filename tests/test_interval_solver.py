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
    solutions = solver.solve(debug=True)
    assert [values for values, _ in solutions] == [{"X": x} for x in range(5, 10)]
    assert "using clue first" in capsys.readouterr().out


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
