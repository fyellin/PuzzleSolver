from fractions import Fraction

import pyintval as iv
import pytest

from solver.interval_solver import MAX_POW, NotExact, power


def test_negative_exponents_are_allowed() -> None:
    result = power(iv.Interval(1, 5), iv.Interval(-98, 98))
    assert result.lo == pytest.approx(5.0 ** -98, rel=1e-9)
    assert result.hi == float(MAX_POW)      # 5 ** 98 is above MAX_POW, so the top is cut


def test_all_negative_exponents_give_at_most_one() -> None:
    result = power(iv.Interval(1, 5), iv.Interval(-98, -1))
    assert result.lo == pytest.approx(5.0 ** -98, rel=1e-9)
    assert result.hi == pytest.approx(1.0)


def test_smallest_result_is_at_a_corner_that_depends_on_the_sign_of_the_exponent() -> None:
    result = power(iv.Interval(2, 50), iv.Interval(-3, 3))
    assert result.lo == pytest.approx(50.0 ** -3, rel=1e-9)
    assert result.hi == pytest.approx(50.0 ** 3, rel=1e-9)


def test_a_result_that_is_always_too_big_is_an_error() -> None:
    with pytest.raises(NotExact):
        power(iv.Interval(100, 200), iv.Interval(20, 30))


def test_positive_exponents_are_unchanged() -> None:
    result = power(iv.Interval(10, 50), iv.Interval(1, 60))
    assert result.lo == pytest.approx(10.0)
    assert result.hi == float(MAX_POW)


def test_exact_negative_exponent_is_exact() -> None:
    assert power(Fraction(5), Fraction(-2)) == Fraction(1, 25)


@pytest.mark.parametrize("b", [1.0, 1.5, 3.0, 5.0])
@pytest.mark.parametrize("e", [-98.0, -7.0, 0.0, 2.0, 98.0])
def test_interval_contains_every_point_inside_it(b: float, e: float) -> None:
    result = power(iv.Interval(1, 5), iv.Interval(-98, 98))
    try:
        value = power(Fraction(b), Fraction(e))
    except NotExact:
        return      # over MAX_POW: not a valid answer anyway
    assert result.lo <= value <= result.hi
