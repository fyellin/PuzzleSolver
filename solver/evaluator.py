import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from operator import itemgetter
from typing import ClassVar, cast

from .clue_types import ClueValue, Letter
from .equation_parser import EquationParser

# standard_wrapper remembers the results for this many distinct argument tuples per evaluator
MAX_CACHE_SIZE = 1 << 17

type WrapperType[C, W] = Callable[[Evaluator[C, W], dict[Letter, int]], Iterable[W]]


@dataclass
class Evaluator[C, W]:
    _wrapper: WrapperType[C, W]
    _compiled_code: Callable[[dict[Letter, int]], C]
    _expression: str
    _vars: Sequence[Letter]
    _equation_parser: ClassVar[EquationParser | None] = None
    _cache: dict[tuple, tuple[str, ...]] = field(default_factory=dict, init=False, repr=False,
                                                 compare=False)
    # Takes a dictionary of letter values and returns the tuple of values of our variables
    _get_args: Callable[[dict[Letter, int]], tuple[int, ...]] = field(init=False, repr=False,
                                                                      compare=False)

    # The same as calling the evaluator, but without a Python function call in between.
    call: Callable[[dict[Letter, int]], Iterable[W]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.call = partial(self._wrapper, self)
        match self._vars:
            case []:
                self._get_args = lambda _: ()
            case [only_var]:
                self._get_args = lambda value_dict: (value_dict[only_var],)
            case _:
                self._get_args = itemgetter(*self._vars)  # returns a tuple for 2 or more items

    @classmethod
    def create_evaluator(cls, expression: str,
                         mapping: Mapping[str, Callable] | None = None,
                         wrapper: WrapperType | None = None,
                         *, outer_vars: Sequence[Letter] | None = None,
                         lambda_name: str | None = None) -> Evaluator:
        result, = cls.create_evaluators(expression, mapping, wrapper,
                                        outer_vars=outer_vars,
                                        lambda_name=lambda_name)
        return result

    @classmethod
    def create_evaluators(cls, expression: str,
                          mapping: Mapping[str, Callable] | None = None,
                          wrapper: WrapperType | None = None,
                          *, outer_vars: Sequence[Letter] | None = None,
                          lambda_name: str | None = None) -> Sequence[Evaluator]:
        if cls._equation_parser is None:
            cls._equation_parser = EquationParser()
        if mapping is None:
            mapping = {}
        wrapper = wrapper or cls.standard_wrapper

        parses = cls._equation_parser.parse(expression)
        my_globals = {'fact': cls.factorial, 'sqrt': cls.sqrt, 'math': math, **mapping}
        mapping_vars = set(mapping.keys())
        evaluators = []
        if outer_vars is not None:
            outer_vars = sorted(outer_vars)
        for parse in parses:
            if outer_vars is not None:
                assert set(parse.vars()) <= set(outer_vars)
                variables = outer_vars
            else:
                variables = cast(Sequence[Letter], sorted(parse.vars()))
            expression = parse.to_string(mapping_vars, False)
            code = f"lambda {', '.join(variables)}: {expression}"
            compiled_code = eval(code, my_globals, {})
            if lambda_name is not None:
                compiled_code.__name__ = compiled_code.__qual_name__ = lambda_name
            evaluators.append(Evaluator(wrapper, compiled_code, expression, variables))
        return evaluators

    @staticmethod
    def factorial(i):
        if (j := int(i)) == i and j >= 0:
            return math.factorial(j)
        raise ArithmeticError

    @staticmethod
    def sqrt(i):
        if i >= 0:
            result = math.isqrt(i)
            if result * result == i:
                return result
        raise ArithmeticError

    @property
    def vars(self) -> Sequence[Letter]:
        return self._vars

    @property
    def compiled_code(self) -> Callable[[dict[Letter, int]], C]:
        return self._compiled_code

    def standard_wrapper(self, value_dict: dict[Letter, int]) -> Iterable[str]:
        # The result depends only on the values of our variables, and the search asks about
        # the same few values over and over, so remember the answers.
        args = self._get_args(value_dict)
        try:
            return self._cache[args]
        except KeyError:
            pass
        try:
            result = self._compiled_code(*args)
            int_result = int(result)
            answer = (str(int_result),) if result == int_result > 0 else ()
        except ArithmeticError:
            answer = ()
        if len(self._cache) < MAX_CACHE_SIZE:
            self._cache[args] = answer
        return answer

    def raw_call(self, value_dict: dict[Letter, int]) -> C:
        return self._compiled_code(*(value_dict[x] for x in self._vars))

    def set_wrapper(self, wrapper: WrapperType[C, W]):
        self._wrapper = wrapper
        self.call = partial(wrapper, self)

    def __str__(self):
        return '<' + self._expression + '>'

    def __repr__(self):
        return str(self)

    def __call__(self, arg: dict[Letter, int]) -> Iterable[ClueValue]:
        return self._wrapper(self, arg)

    __hash__ = object.__hash__

    __eq__ = object.__eq__
