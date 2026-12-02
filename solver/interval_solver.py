"""Constraint propagation over interval arithmetic, for puzzles whose clues are equations."""
import bisect
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from typing import Self

import pyintval as iv  # pip install pyintval

from .evaluator import Evaluator

__all__ = ["ClueEquations", "IntervalSolver"]

# --------------------------------------------------------------------------
# Interval arithmetic, provided by pyintval
#
# iv.Interval(lo, hi) is a range with ordinary float ends (.lo and .hi).
# Its +, -, *, / and ** round outward, so the true result is always inside
# the range returned.
#
# This puzzle never needs fact(x) with x > MAX_FACT, or pow(a, b) bigger than MAX_POW.  Anything
# beyond those limits is treated as an error, so no float can overflow.
# --------------------------------------------------------------------------
MAX_POW = 10 ** 20                       # pow(a, b) is never bigger than this in this puzzle
LOG10_MAX_POW = 20
MAX_FACT = 20                            # fact(x) with x > 20 is never needed in this puzzle


def interval(lo, hi):
    return iv.Interval(lo, hi)


class NotExact(ArithmeticError):
    pass


def _is_exact(*args) -> bool:
    return not any(isinstance(a, iv.Interval) for a in args)


def power(b, e):
    """b ** e.  Exact (Fractions) if both arguments are exact; otherwise interval arithmetic.

    Raises ArithmeticError if the clue cannot be valid:
    Exact: if the result is irrational, or is bigger than MAX_POW.
    Interval: if even the smallest result is bigger than MAX_POW.  Every base must be >= 1, but
    an exponent may be negative or zero.  Then b ** e grows with e, and it is monotone in b
    (growing if e > 0, shrinking if e < 0), so the smallest and largest results are at corners
    of the box [b.lo, b.hi] x [e.lo, e.hi].  Results above MAX_POW would have raised an error,
    so the top of the range is cut to MAX_POW.
    """
    if _is_exact(b, e):
        b, e = Fraction(b), Fraction(e)
        if e.denominator == 1:
            result = b ** int(e)
        else:
            # rational exponent: only accept an exact root
            r = round(float(b) ** (1 / e.denominator))
            for c in (r - 1, r, r + 1):
                if c > 0 and Fraction(c) ** e.denominator == b:
                    result = Fraction(c) ** e.numerator
                    break
            else:
                raise NotExact
        if result > MAX_POW:
            raise NotExact
        return result
    if not isinstance(b, iv.Interval):
        b = iv.Interval(b)
    if not isinstance(e, iv.Interval):
        e = iv.Interval(e)
    assert b.lo >= 1, "puzzle powers have base >= 1"

    def too_big(base, exp):                 # would base ** exp exceed MAX_POW?
        return exp * math.log10(base) > LOG10_MAX_POW

    corners = [(base, exp) for base in (b.lo, b.hi) for exp in (e.lo, e.hi)]
    big = [too_big(base, exp) for base, exp in corners]
    if all(big):                            # even the smallest result is too big
        raise NotExact
    if not any(big):
        return b ** e                       # safe: pyintval computes it directly
    values = [iv.Interval(float(MAX_POW)) if is_big else iv.Interval(base) ** iv.Interval(exp)
              for (base, exp), is_big in zip(corners, big)]
    return iv.Interval(min(v.lo for v in values), max(v.hi for v in values))


def factorial(x):
    """n!.  Exact (Fraction) if x is exact; otherwise interval arithmetic.

    Raises ArithmeticError if the clue cannot be valid, i.e. if x is not a whole number between
    0 and MAX_FACT (exact), or if every value in the range x is greater than MAX_FACT (interval).
    Interval: factorial is increasing for whole numbers >= 1, so the range is [lo!, hi!].
    Values above MAX_FACT would have raised an error, so the top of the range is cut to MAX_FACT.
    """
    if _is_exact(x):
        x = Fraction(x)
        if x.denominator != 1 or not 0 <= x <= MAX_FACT:
            raise NotExact
        return Fraction(math.factorial(int(x)))
    lo, hi = math.ceil(x.lo), min(math.floor(x.hi), MAX_FACT)
    if lo > hi:
        raise NotExact
    return iv.Interval(iv.Interval(math.factorial(lo)).lo, iv.Interval(math.factorial(hi)).hi)


MAX_ALLOWED_VALUES = 100_000    # a clue constrained by one-clue lambdas lists its allowed values

type Domains = dict[str, list[int]]
type ClueConstraint = tuple[str, Callable[[str], bool]]
type Arc = tuple[int, str]      # (clue index, letter): prune the letter using only that clue


@dataclass(frozen=True)
class ClueEquations:
    """
    Everything the solver knows about one clue.  The evaluators must all give the same whole
    number, which has "length" digits.  The name identifies the clue in messages.  "bounds" is an
    optional inclusive (low, high) range that tightens the range that the length allows.
    """
    name: str
    evaluators: Sequence[Evaluator]
    length: int
    bounds: tuple[int, int] | None = None

    def __post_init__(self) -> None:
        lo, hi = self.band
        if lo > hi:
            raise ValueError(f"Clue {self.name}: bounds {self.bounds} do not allow any "
                             f"{self.length}-digit number")

    @cached_property
    def uses(self) -> frozenset[str]:
        """The letters that appear in the clue's equations."""
        return frozenset(v for ev in self.evaluators for v in ev.vars)

    @cached_property
    def band(self) -> tuple[int, int]:
        """The smallest and largest whole numbers that the answer can be."""
        lo, hi = 10 ** (self.length - 1), 10 ** self.length - 1
        if self.bounds is not None:
            lo, hi = max(lo, self.bounds[0]), min(hi, self.bounds[1])
        return lo, hi


class IntervalSolver:
    """
    Solves for letter values using Evaluators.  Each clue (a ClueEquations) has one or more
    Evaluators, which must all give the same whole number, with the right number of digits.

    Each letter has a sorted domain.  An equation is "possible" if evaluating it over the intervals
    [min(domain), max(domain)] can still land inside its band.  Propagation shaves impossible
    values off either end of each domain; when that stalls, we branch on the smallest domain.
    Letters must all have different values.  Evaluator.raw_call works with both Fractions and
    Intervals, provided the mapping given to the Evaluator uses power() and factorial().
    """
    equations: Sequence[ClueEquations]
    items: Sequence[int]
    letters: Sequence[str]
    _clues_of: dict[str, list[int]]
    _arcs: dict[str, list[Arc]]
    _affected: dict[str, list[int]]
    _group_of: dict[int, list[int]]
    _range_cache: dict
    _allowed: list[list[int] | None]
    _unary: list[list[Callable[[str], bool]]]
    debug: bool
    debug_propagate: bool
    max_debug_depth: int | None
    clue_possible_calls: int

    def __init__(self, equations: Sequence[ClueEquations], items: Iterable[int], *,
                 ordered_groups: Sequence[Sequence[str]] = ()) -> None:
        """
        ordered_groups lists groups of clue names whose values must be strictly increasing, in
        the order given.  Each clue may be in at most one group.  Propagation uses this to reject
        a letter value when some clue could not fit between its neighbors, instead of waiting for
        check_solution on a full assignment.
        """
        names = [equation.name for equation in equations]
        if len(set(names)) != len(names):
            raise ValueError(f"Clue names must be unique: {names}")
        self.debug = self.debug_propagate = False
        self.max_debug_depth = None
        self.clue_possible_calls = 0
        self.equations = equations
        self.items = list(items)
        uses = [equation.uses for equation in equations]
        self.letters = sorted(set().union(*uses))
        index_of = {name: i for i, name in enumerate(names)}
        self._group_of = {}
        for names_in_group in ordered_groups:
            if unknown := [name for name in names_in_group if name not in index_of]:
                raise ValueError(f"Unknown clue names in ordered group: {unknown}")
            group = [index_of[name] for name in names_in_group]
            for name, i in zip(names_in_group, group):
                if i in self._group_of:
                    raise ValueError(f"Clue {name} is in more than one ordered group")
                self._group_of[i] = group
        self._unary = [[] for _ in equations]
        for name, predicate in self.clue_constraints():
            if name not in index_of:
                raise ValueError(f"Unknown clue name in a constraint: {name}")
            self._unary[index_of[name]].append(predicate)
        self._allowed = [self._allowed_values(i) for i in range(len(equations))]
        self._clues_of = {c: [i for i, used in enumerate(uses) if c in used] for c in self.letters}
        # A change to letter c changes its clues, and so also every clue that is ordered against them.
        self._affected = {c: sorted({j for i in self._clues_of[c] for j in self._group_of.get(i, [i])})
                          for c in self.letters}
        # When letter c changes, these (clue, letter) pairs may be able to prune something new.
        self._arcs = {c: [(i, o) for i in self._affected[c] for o in sorted(uses[i] - {c})]
                      for c in self.letters}
        self._range_cache = {}

    @classmethod
    def from_clue_text(cls, clue_text: str, lengths: Sequence[int], items: Iterable[int],
                       bounds: Mapping[str, tuple[int, int]] | None = None, *,
                       ordered_groups: Sequence[Sequence[str]] = ()) -> Self:
        """
        Builds a solver from the text of the clues and the (sorted) lengths of their answers.
        Blank lines and lines starting with "#" are ignored.  Every other line is the clue's name
        followed by a space (or by "." and a space), and then the clue's equation(s).  The name is
        a string, and identifies the clue in messages.  lengths[i] is the length of the answer to
        the i-th clue line.  "bounds" maps the name of a clue to an inclusive (low, high) range
        that is tighter than the one its length gives.  ordered_groups is as for the constructor.
        """
        mapping = {'fact': factorial, 'pow': power}
        lines = [line.strip() for line in clue_text.splitlines()]
        lines = [line for line in lines if line and not line.startswith("#")]
        if len(lines) != len(lengths):
            raise ValueError(f"{len(lines)} clues, but {len(lengths)} lengths")
        bounds = dict(bounds or {})
        equations = []
        for line, length in zip(lines, lengths):
            name, _, text = line.partition(" ")
            name, text = name.removesuffix("."), text.strip()
            if not name or not text:
                raise ValueError(f"Expected a name and an equation: {line!r}")
            evaluators = Evaluator.create_evaluators(text, mapping=mapping)
            equations.append(ClueEquations(name, evaluators, length, bounds.pop(name, None)))
        if bounds:
            raise ValueError(f"Bounds given for clues that do not exist: {sorted(bounds)}")
        return cls(equations, items, ordered_groups=ordered_groups)

    def check_solution(self, letters: Mapping[str, int], answers: Sequence[int]) -> bool:
        """Called with a complete assignment.  Override to add constraints between clues."""
        return True

    def clue_constraints(self) -> Sequence[ClueConstraint]:
        """
        Override to return (clue name, predicate) pairs.  The predicate is given the clue's answer
        as a string and returns True if that answer is allowed.  A clue may have several.
        """
        return []

    def _allowed_values(self, index: int) -> list[int] | None:
        """The sorted values of a clue that pass all of its one-clue constraints, or None if it
        has none, or if there are too many values in its band to list."""
        predicates = self._unary[index]
        if not predicates:
            return None
        lo, hi = self.equations[index].band
        if hi - lo + 1 > MAX_ALLOWED_VALUES:
            return None
        allowed = [v for v in range(lo, hi + 1) if all(p(str(v)) for p in predicates)]
        if not allowed:
            raise ValueError(f"Clue {self.equations[index].name}: no value passes its constraints")
        return allowed

    def _value_range(self, index: int, dom: Domains) -> tuple[int, int] | None:
        """
        The (low, high) whole numbers that equation number index might still have, given the
        current letter domains, or None if it can have none.  An equation whose letters all have a
        single value is evaluated exactly; any other equation is evaluated over the interval
        [min(domain), max(domain)] of each letter.  The answer depends only on those ends and on
        which domains are single values, so it is cached on them.
        """
        equation = self.equations[index]
        key = (index, *[(dom[c][0], dom[c][-1], len(dom[c]) == 1) for c in sorted(equation.uses)])
        try:
            return self._range_cache[key]
        except KeyError:
            pass
        if len(self._range_cache) > 2_000_000:
            self._range_cache.clear()
        result = self._compute_range(index, dom)
        self._range_cache[key] = result
        return result

    def _compute_range(self, index: int, dom: Domains) -> tuple[int, int] | None:
        equation = self.equations[index]
        lo, hi = equation.band         # plain whole numbers
        exact = None
        for ev in equation.evaluators:   # all the equations of a clue must agree
            if all(len(dom[c]) == 1 for c in ev.vars):
                try:
                    v = ev.raw_call({c: Fraction(dom[c][0]) for c in ev.vars})
                except ArithmeticError:
                    return None
                if v.denominator != 1 or (exact is not None and v != exact):
                    return None
                exact = v
            else:
                try:
                    r = ev.raw_call({c: interval(dom[c][0], dom[c][-1]) for c in ev.vars})
                except ArithmeticError:
                    return None
                if r.is_empty:
                    return None
                lo, hi = max(lo, r.lo), min(hi, r.hi)   # r.lo, r.hi are plain floats
        if exact is not None:
            if not lo <= exact <= hi:       # Python compares ints and floats exactly
                return None
            if not all(p(str(int(exact))) for p in self._unary[index]):
                return None
            return int(exact), int(exact)
        lo, hi = math.ceil(lo), math.floor(hi)      # some whole number must fit
        allowed = self._allowed[index]
        if allowed is not None:         # move each end to the nearest value that is allowed
            first = bisect.bisect_left(allowed, lo)
            last = bisect.bisect_right(allowed, hi) - 1
            if first > last:
                return None
            lo, hi = allowed[first], allowed[last]
        return (lo, hi) if lo <= hi else None

    def clue_possible(self, index: int, dom: Domains) -> bool:
        """
        Can equation number index still land in its band, given the current letter domains?
        If the clue is in an ordered group, the whole group must also still fit in increasing
        order.
        """
        self.clue_possible_calls += 1
        if self._value_range(index, dom) is None:
            return False
        group = self._group_of.get(index)
        return group is None or self._group_fits(group, dom)

    def _group_fits(self, group: Sequence[int], dom: Domains) -> bool:
        """Each clue must be larger than the smallest the one before it can be, and smaller than
        the largest the one after it can be."""
        ranges = [self._value_range(j, dom) for j in group]
        if None in ranges:
            return False
        lows = []
        low = -math.inf
        for lo, _ in ranges:
            low = max(lo, low + 1)
            lows.append(low)
        high = math.inf
        for k in range(len(ranges) - 1, -1, -1):
            high = min(ranges[k][1], high - 1)
            if lows[k] > high:
                return False
        return True

    @staticmethod
    def _show(domain: Sequence[int]) -> str:
        """A compact description of a domain."""
        if len(domain) <= 4:
            return str(list(domain))
        return f"[{domain[0]}..{domain[-1]}] ({len(domain)})"

    def _trace(self, depth: int, message: str) -> None:
        """Print a debugging message, indented to show how deep we are in the search."""
        if self.max_debug_depth is None or depth <= self.max_debug_depth:
            print(" | " * depth + message)

    def propagate(self, dom: Domains, changes: Iterable[tuple[str, list[int]]],
                  depth: int = 0) -> bool:
        """
        Shave impossible values off each end of every domain until stable.
        dom is modified in place, so the caller must pass a copy that it is willing to lose.
        "changes" is a list of (letter, new_domain) pairs: dom was stable until each letter's
        domain is replaced by new_domain.  A letter that is not yet in dom is simply added, so
        the first call can pass an empty dom and the starting domain of every letter.
        """
        pending: dict[Arc, None] = {}      # Used as an ordered set: first in, first

        def trace(message: str) -> None:
            if self.debug_propagate:
                self._trace(depth, message)

        def queue_letter(letter: str) -> None:
            """Schedule everything that depends on the ends of this letter's domain."""
            pending.update(dict.fromkeys(self._arcs[letter]))
            pending.update(dict.fromkeys((i, letter) for i in self._affected[letter]))

        def shrink(letter: str, new_domain: list[int]) -> bool:
            """Install a smaller domain, and schedule the letters that it affects."""
            old_domain = dom.get(letter)
            trace(f"{letter}: {'' if old_domain is None else self._show(old_domain) + ' -> '}"
                  f"{self._show(new_domain)}")
            dom[letter] = new_domain
            if not new_domain:
                trace(f"{letter}: domain is empty")
                return False
            queue_letter(letter)
            if len(new_domain) == 1:    # all-different: remove a fixed value elsewhere
                v = new_domain[0]
                for other in dom:   # letters that are not in dom yet cannot have v removed
                    if other != letter and v in dom[other]:
                        if not shrink(other, [x for x in dom[other] if x != v]):
                            return False
            return True

        for letter, new_domain in changes:
            if not shrink(letter, new_domain):
                return False
        trace(f"start: {len(pending)} pending")
        while pending:
            arc = next(iter(pending))
            del pending[arc]
            clue, ch = arc
            d = dom[ch]
            trace(f"examine {ch} {self._show(d)} using clue {self.equations[clue].name}; still pending: {len(pending)}")
            if len(d) == 1:
                # Nothing to prune.  A clue with a free letter gets checked when that letter is
                # pruned, so only a clue whose letters are all fixed needs checking here.
                if all(len(dom[c]) == 1 for c in self.equations[clue].uses) \
                        and not self.clue_possible(clue, dom):
                    trace(f"{ch}={d[0]}: clue {self.equations[clue].name} is impossible")
                    return False
                continue
            for side in (0, -1):
                removed = []
                while d:
                    saved, dom[ch] = dom[ch], [d[side]]
                    possible = self.clue_possible(clue, dom)
                    dom[ch] = saved
                    if possible:
                        break
                    removed.append(d[side])
                    d = d[1:] if side == 0 else d[:-1]
                if removed:
                    trace(f"{ch}: removed {self._show(removed)} from the {'bottom' if side == 0 else 'top'}"
                          f" because of clue {self.equations[clue].name}")
                if not d:
                    return False
            if len(d) != len(dom[ch]) and not shrink(ch, d):
                return False
        return True

    def solve(self, debug: bool = False, max_debug_depth: int | None = None,
              debug_propagate: bool = False) -> list[tuple[dict[str, int], list[int]]]:
        """
        Returns a list of (letter values, clue answers) pairs.
        debug traces the search.  debug_propagate separately traces what propagate() does.
        max_debug_depth, if not None, hides the messages of searches deeper than that.
        """
        solutions = []
        self.debug = debug
        self.debug_propagate = debug_propagate
        self._range_cache.clear()
        self.max_debug_depth = max_debug_depth
        self.clue_possible_calls = 0
        if len(self.items) < len(self.letters):
            return solutions    # The letters must all differ, so there are not enough values.

        def search(dom: Domains, changes: Iterable[tuple[str, list[int]]], depth: int = 0) -> None:
            def trace(message: str) -> None:
                if self.debug:
                    self._trace(depth, message)

            if self.debug:
                old_fixed = {c for c, d in dom.items() if len(d) == 1}
                old_total = sum(len(d) for d in dom.values())
            if not self.propagate(dom, changes, depth):
                trace("contradiction: abandoning this branch")
                return
            if self.debug:
                new_fixed = sorted({c for c, d in dom.items() if len(d) == 1} - old_fixed)
                total = sum(len(d) for d in dom.values())
                trace(f"propagated: total domain size {old_total} -> {total}; "
                      f"newly fixed: {''.join(new_fixed) or 'none'}")
            free = [c for c in self.letters if len(dom[c]) > 1]
            if not free:
                fixed = {c: dom[c][0] for c in self.letters}
                # Every clue is known to be valid, so its first equation gives the answer.
                exact = {c: Fraction(v) for c, v in fixed.items()}
                answers = [int(eq.evaluators[0].raw_call(exact)) for eq in self.equations]
                if self.check_solution(fixed, answers):
                    trace(f"SOLUTION: {fixed}")
                    solutions.append((fixed, answers))
                else:
                    trace(f"rejected by check_solution: {answers}")
                return
            ch = min(free, key=lambda c: len(dom[c]))
            d = dom[ch]
            parts = [[v] for v in d] if len(d) <= 12 else [d[:len(d) // 2], d[len(d) // 2:]]
            trace(f"branching on {ch} {self._show(d)} into {len(parts)} parts")
            for i, part in enumerate(parts, start=1):
                trace(f"branch {i}/{len(parts)}: {ch} = {self._show(part)}")
                search(dict(dom), [(ch, part)], depth + 1)  # a fresh copy of dom for each piece

        search({}, [(c, list(self.items)) for c in self.letters])
        print(f"clue_possible was called {self.clue_possible_calls} times")
        return solutions
