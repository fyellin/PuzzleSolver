import pytest

from solver import evaluator as evaluator_module
from solver.evaluator import Evaluator


def test_results_are_cached_and_correct():
    evaluator = Evaluator.create_evaluator('A*B')
    assert tuple(evaluator({'A': 3, 'B': 4})) == ('12',)
    assert tuple(evaluator({'A': 3, 'B': 4, 'C': 99})) == ('12',)  # extra letters are ignored
    assert len(evaluator._cache) == 1
    assert tuple(evaluator({'A': 4, 'B': 3})) == ('12',)
    assert len(evaluator._cache) == 2


def test_any_number_of_variables():
    assert tuple(Evaluator.create_evaluator('7*6')({})) == ('42',)  # no variables
    assert tuple(Evaluator.create_evaluator('A*A')({'A': 5, 'B': 1})) == ('25',)  # one
    assert tuple(Evaluator.create_evaluator('A+B+C')({'A': 1, 'B': 2, 'C': 3})) == ('6',)  # several


def test_call_follows_set_wrapper():
    evaluator = Evaluator.create_evaluator('A+1')
    assert tuple(evaluator.call({'A': 1})) == ('2',)
    evaluator.set_wrapper(lambda _evaluator, value_dict: ('custom',))
    assert tuple(evaluator.call({'A': 1})) == tuple(evaluator({'A': 1})) == ('custom',)


def test_missing_variable_is_an_error():
    with pytest.raises(KeyError):
        Evaluator.create_evaluator('A+B')({'A': 1})
    with pytest.raises(KeyError):
        Evaluator.create_evaluator('A')({'B': 1})


def test_rejected_values_are_cached_too():
    evaluator = Evaluator.create_evaluator('A-B')
    assert tuple(evaluator({'A': 1, 'B': 5})) == ()  # not positive
    assert tuple(evaluator({'A': 1, 'B': 5})) == ()
    assert len(evaluator._cache) == 1


def test_arithmetic_errors_give_no_values():
    evaluator = Evaluator.create_evaluator('A/B')
    assert tuple(evaluator({'A': 6, 'B': 3})) == ('2',)
    assert tuple(evaluator({'A': 6, 'B': 0})) == ()  # division by zero
    assert tuple(evaluator({'A': 6, 'B': 0})) == ()


def test_cache_stops_growing_at_the_limit(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(evaluator_module, 'MAX_CACHE_SIZE', 2)
    evaluator = Evaluator.create_evaluator('A+B')
    for a in range(1, 6):
        assert tuple(evaluator({'A': a, 'B': 10})) == (str(a + 10),)
    assert len(evaluator._cache) == 2
