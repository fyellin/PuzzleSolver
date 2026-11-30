"""Constraint propagation over interval arithmetic, for puzzles whose clues are equations."""
import math
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction
from typing import Self

import pyintval as iv  # pip install pyintval

from .evaluator import Evaluator

__all__ = ["IntervalSolver"]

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


class IntervalSolver:
    """
    Solves for letter values using Evaluators.  Equation number i has one or more Evaluators, which
    must all give the same whole number, with lengths[i] digits.

    Each letter has a sorted domain.  An equation is "possible" if evaluating it over the intervals
    [min(domain), max(domain)] can still land inside its band.  Propagation shaves impossible
    values off either end of each domain; when that stalls, we branch on the smallest domain.
    Letters must all have different values.  Evaluator.raw_call works with both Fractions and
    Intervals, provided the mapping given to the Evaluator uses power() and factorial().
    """
    evaluators: Sequence[Sequence[Evaluator]]
    items: Sequence[int]
    _bands: list[tuple[int, int]]
    letters: Sequence[str]
    _clues_of: dict[str, list[int]]
    _arcs: dict[str, list[Arc]]
    _uses: list[frozenset[str]]
    debug: bool
    clue_possible_calls: int

    def __init__(self, evaluators: Sequence[Sequence[Evaluator]], lengths: Sequence[int],
                 items: Iterable[int]) -> None:
        assert len(evaluators) == len(lengths)
        self.clue_possible_calls = 0
        self.evaluators = evaluators
        self.items = list(items)
        self._bands = [(10 ** (length - 1), 10 ** length - 1) for length in lengths]
        self._uses = [frozenset(v for ev in evs for v in ev.vars) for evs in evaluators]
        self.letters = sorted(set().union(*self._uses))
        self._clues_of = {c: [i for i, uses in enumerate(self._uses) if c in uses]
                          for c in self.letters}
        # When letter c changes, these (clue, letter) pairs may be able to prune something new.
        self._arcs = {c: [(i, o) for i in self._clues_of[c] for o in sorted(self._uses[i] - {c})]
                      for c in self.letters}

    @classmethod
    def from_clue_text(cls, clue_text: str, lengths: Sequence[int], items: Iterable[int]) -> Self:
        """
        Builds a solver from the text of the clues and the (sorted) lengths of their answers.
        Each line of clue_text is a three-character clue number followed by the clue's
        equation(s).  lengths[i] is the length of the answer to clue i + 1.
        """
        mapping = {'fact': factorial, 'pow': power}
        evaluators = []
        for number, line in enumerate(clue_text.strip().splitlines(), start=1):
            assert number == int(line[0:3])
            evaluators.append(Evaluator.create_evaluators(line[3:].strip(), mapping=mapping))
        return cls(evaluators, lengths, items)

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
        lo, hi = self._bands[index]         # plain whole numbers
        exact = None
        for ev in self.evaluators[index]:   # all the equations of a clue must agree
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

    def propagate(self, dom: Domains, change: tuple[str, list[int]] | None = None,
                  depth: int = 0) -> bool:
        """
        Shave impossible values off each end of every domain until stable.
        dom is modified in place, so the caller must pass a copy that it is willing to lose.
        "change" is a (letter, new_domain) pair: dom was stable until this letter's domain is
        replaced by the smaller new_domain.  None means that anything might have changed.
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
            if new_domain != dom[letter]:
                trace(f"{letter}: {self._show(dom[letter])} -> {self._show(new_domain)}")
            dom[letter] = new_domain
            if not new_domain:
                trace(f"{letter}: domain is empty")
                return False
            queue_letter(letter)
            if len(new_domain) == 1:    # all-different: remove a fixed value elsewhere
                v = new_domain[0]
                for other in self.letters:
                    if other != letter and v in dom[other]:
                        if not shrink(other, [x for x in dom[other] if x != v]):
                            return False
            return True

        for letter, new_domain in ([(c, dom[c]) for c in self.letters] if change is None else [change]):
            if not shrink(letter, new_domain):
                return False
        trace(f"start: {len(pending)} pending")
        while pending:
            arc = next(iter(pending))
            del pending[arc]
            clue, ch = arc
            d = dom[ch]
            trace(f"examine {ch} {self._show(d)} using clue {clue + 1}; still pending: {len(pending)}")
            if len(d) == 1:
                # Nothing to prune.  A clue with a free letter gets checked when that letter is
                # pruned, so only a clue whose letters are all fixed needs checking here.
                if all(len(dom[c]) == 1 for c in self._uses[clue]) \
                        and not self.clue_possible(clue, dom):
                    trace(f"{ch}={d[0]}: clue {clue + 1} is impossible")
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
                          f" because of clue {clue + 1}")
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

        def search(dom: Domains, change: tuple[str, list[int]] | None = None, depth: int = 0) -> None:
            def trace(message: str) -> None:
                self._trace(depth, message)

            if self.debug:
                old_fixed = {c for c, d in dom.items() if len(d) == 1}
                old_total = sum(len(d) for d in dom.values())
            if not self.propagate(dom, change, depth):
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
                answers = [int(evs[0].raw_call(exact)) for evs in self.evaluators]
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
                search(dict(dom), (ch, part), depth + 1)  # a fresh copy of dom for each piece

        search({c: list(self.items) for c in self.letters})
        print(f"clue_possible was called {self.clue_possible_calls} times")
        return solutions
