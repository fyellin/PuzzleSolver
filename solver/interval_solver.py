"""Constraint propagation over interval arithmetic, for puzzles whose clues are equations."""
import math
from collections.abc import Iterable, Mapping, Sequence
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
    Interval: if even the smallest result is bigger than MAX_POW.  In this puzzle every base is
    >= 1 and every exponent is > 0, so b ** e grows with both b and e: the smallest result is
    b.lo ** e.lo and the largest is b.hi ** e.hi.  Results above MAX_POW would have raised an
    error, so the top of the range is cut to MAX_POW.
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
    assert b.lo >= 1 and e.lo > 0, "puzzle powers have base >= 1, exponent > 0"

    def too_big(base, exp):                 # would base ** exp exceed MAX_POW?
        return exp * math.log10(base) > LOG10_MAX_POW

    if too_big(b.lo, e.lo):
        raise NotExact
    if too_big(b.hi, e.hi):
        low = (iv.Interval(b.lo) ** iv.Interval(e.lo)).lo
        return iv.Interval(low, float(MAX_POW))
    return b ** e                           # safe: pyintval computes it directly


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


type Domains = dict[str, list[int]]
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
    debug: bool
    clue_possible_calls: int

    def __init__(self, equations: Sequence[ClueEquations], items: Iterable[int]) -> None:
        names = [equation.name for equation in equations]
        if len(set(names)) != len(names):
            raise ValueError(f"Clue names must be unique: {names}")
        self.clue_possible_calls = 0
        self.equations = equations
        self.items = list(items)
        uses = [equation.uses for equation in equations]
        self.letters = sorted(set().union(*uses))
        self._clues_of = {c: [i for i, used in enumerate(uses) if c in used] for c in self.letters}
        # When letter c changes, these (clue, letter) pairs may be able to prune something new.
        self._arcs = {c: [(i, o) for i in self._clues_of[c] for o in sorted(uses[i] - {c})]
                      for c in self.letters}

    @classmethod
    def from_clue_text(cls, clue_text: str, lengths: Sequence[int], items: Iterable[int],
                       bounds: Mapping[str, tuple[int, int]] | None = None) -> Self:
        """
        Builds a solver from the text of the clues and the (sorted) lengths of their answers.
        Blank lines and lines starting with "#" are ignored.  Every other line is the clue's name
        followed by a space (or by "." and a space), and then the clue's equation(s).  The name is
        a string, and identifies the clue in messages.  lengths[i] is the length of the answer to
        the i-th clue line.  "bounds" maps the name of a clue to an inclusive (low, high) range
        that is tighter than the one its length gives.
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
        return cls(equations, items)

    def check_solution(self, letters: Mapping[str, int], answers: Sequence[int]) -> bool:
        """Called with a complete assignment.  Override to add constraints between clues."""
        return True

    def clue_possible(self, index: int, dom: Domains) -> bool:
        """
        Can equation number index still land in its band, given the current letter domains?
        An equation whose letters all have a single value is evaluated exactly; any other
        equation is evaluated over the interval [min(domain), max(domain)] of each letter.
        """
        self.clue_possible_calls += 1
        lo, hi = self.equations[index].band         # plain whole numbers
        exact = None
        for ev in self.equations[index].evaluators:   # all the equations of a clue must agree
            if all(len(dom[c]) == 1 for c in ev.vars):
                try:
                    v = ev.raw_call({c: Fraction(dom[c][0]) for c in ev.vars})
                except ArithmeticError:
                    return False
                if v.denominator != 1 or (exact is not None and v != exact):
                    return False
                exact = v
            else:
                try:
                    r = ev.raw_call({c: interval(dom[c][0], dom[c][-1]) for c in ev.vars})
                except ArithmeticError:
                    return False
                if r.is_empty:
                    return False
                lo, hi = max(lo, r.lo), min(hi, r.hi)   # r.lo, r.hi are plain floats
        if exact is not None:
            return lo <= exact <= hi      # Python compares ints and floats exactly
        return math.ceil(lo) <= math.floor(hi)      # some whole number fits

    @staticmethod
    def _show(domain: Sequence[int]) -> str:
        """A compact description of a domain."""
        if len(domain) <= 4:
            return str(list(domain))
        return f"[{domain[0]}..{domain[-1]}] ({len(domain)})"

    def _trace(self, depth: int, message: str) -> None:
        """Print a debugging message, indented to show how deep we are in the search."""
        if self.debug:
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
            self._trace(depth, message)

        def queue_letter(letter: str) -> None:
            """Schedule everything that depends on the ends of this letter's domain."""
            pending.update(dict.fromkeys(self._arcs[letter]))
            pending.update(dict.fromkeys((i, letter) for i in self._clues_of[letter]))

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

    def solve(self, debug: bool = False) -> list[tuple[dict[str, int], list[int]]]:
        """Returns a list of (letter values, clue answers) pairs."""
        solutions = []
        self.debug = debug
        self.clue_possible_calls = 0
        if len(self.items) < len(self.letters):
            return solutions    # The letters must all differ, so there are not enough values.

        def search(dom: Domains, changes: Iterable[tuple[str, list[int]]], depth: int = 0) -> None:
            def trace(message: str) -> None:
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
