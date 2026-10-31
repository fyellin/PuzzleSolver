import re
from collections.abc import Callable, Sequence

from .clue import Clue
from .clue_types import Location


class Clues:
    @staticmethod
    def get_locations_from_grid(grid: str) -> Sequence[Location]:
        grid = grid.strip()
        return [(row + 1, column + 1)
                for row, line in enumerate(grid.splitlines())
                for column, item in enumerate(line)
                if item.upper() == 'X']

    @classmethod
    def create_from_text(cls, across: str, down: str, locations: Sequence[Location] | str
                         ) -> Sequence[Clue]:
        if isinstance(locations, str):
            locations = Clues.get_locations_from_grid(locations)
        result: list[Clue] = []
        for lines, is_across, letter in ((across, True, 'a'), (down, False, 'd')):
            for line in lines.splitlines():
                line = line.strip()
                if not line:
                    continue
                match = re.fullmatch(r'(\d+) (.*) \((\d+)\)', line)
                if not match:
                    raise ValueError(f'Cannot create a match from "{line}"')
                number = int(match.group(1))
                location = locations[number - 1]
                clue = Clue(f'{number}{letter}', is_across, location,
                            int(match.group(3)), expression=match.group(2).strip())
                result.append(clue)
        return result

    @classmethod
    def create_from_text2(
            cls, across: str, down: str, across_lengths: str, down_lengths: str,
            *,
            create_unmatched_clues: bool = False,
            has_length: bool = False,
            rewrite_expression: Callable[[str], str] | None = None
    ) -> Sequence[Clue]:
        all_clue_info = cls.clue_info_from_clue_sizes(across_lengths, down_lengths)
        result: list[Clue] = []
        if not rewrite_expression:
            def rewrite_expression(x: str) -> str:
                return x
        pattern = re.compile(r'(\d+) (.*) \((\d+)\)' if has_length else r'(\d+) (.*)')
        for lines, is_across in ((across, True), (down, False)):
            for line in lines.splitlines():
                line = line.strip()
                if not line:
                    continue
                match = pattern.fullmatch(line)
                if not match:
                    raise ValueError(f'Cannot create a match from "{line}"')
                number = int(match.group(1))
                try:
                    name, location, length = all_clue_info.pop((number, is_across))
                except KeyError:
                    print(f'Cannot find a clue {number}{across}')
                    continue
                if has_length and length != int(match.group(3)):
                    print(f'Length mismatch for clue {number}{across}')
                expression = rewrite_expression(match.group(2).strip())
                clue = Clue(name, is_across, location, length, expression=expression)
                result.append(clue)
        for (number, is_across), (name, location, length) in all_clue_info.items():
            if create_unmatched_clues:
                clue = Clue(name, is_across, location, length)
                result.append(clue)
            else:
                print(f"No information given for clue {number}{"a" if is_across else "d"}")
        return result

    @staticmethod
    def clue_info_from_clue_sizes(across: str, down: str
                                  ) -> dict[tuple[int, bool], tuple[str, tuple[int, int], int]]:
        clues = []
        starts = set()
        for is_across, info in (True, across), (False, down):
            for x, row_info in enumerate(info.split('/'), start=1):
                y = 1
                for length in [int(x, 26) for x in list(row_info)]:
                    if length != 1:
                        location = (x, y) if is_across else (y, x)
                        clues.append((is_across, location, length))
                        starts.add(location)
                    y += length
        starts = {start: index for index, start in enumerate(sorted(starts), start=1)}
        return {(starts[location], is_across): (name, location, length)
                for is_across, location, length in clues
                for name in [f'{starts[location]}{"a" if is_across else "d"}']}

    @classmethod
    def clues_from_clue_sizes(cls, across: str, down: str, *,
                              across_names: Sequence[str] | None = None,
                              down_names: Sequence[str] | None = None,
                              ) -> list[Clue]:
        assert (across_names is None) == (down_names is None)
        info = cls.clue_info_from_clue_sizes(across, down)
        if across_names is None:
            return [Clue(name, is_across, location, length)
                    for (number, is_across), (name, location, length) in info.items()]
        else:
            clues = []
            keys = sorted(info.keys())
            across_names, down_names = list(across_names), list(down_names)
            for (number, is_across) in keys:
                _, location, length = info.pop((number, is_across))
                name = (across_names if is_across else down_names).pop(0)
                clues.append(Clue(name, is_across, location, length))
            return clues

    @classmethod
    def clue_map_from_clue_sizes(cls, across: str, down: str) -> dict[tuple[int, bool], Clue]:
        info = cls.clue_info_from_clue_sizes(across, down)
        return {(number, is_across): Clue(name, is_across, location, length)
                for (number, is_across), (name, location, length) in info.items()}
