"""
Style test: every module, class and function of the application code has a bilingual docstring and type hints
Тест стиля: у каждого модуля, класса и функции кода приложения есть двуязычный docstring и аннотации типов

The rules are described in docs/docstring-style.md (item 7.2 of docs/archive/stage-7-docstrings.md).
Правила описаны в docs/docstring-style.md (пункт 7.2 в docs/archive/stage-7-docstrings.md).
"""

import ast
import re
from pathlib import Path

import pytest

SOURCE_DIR = Path(__file__).resolve().parents[2] / 'src'
CYRILLIC = re.compile('[а-яА-ЯёЁ]')
SECTION = re.compile(r'^\s*(Args|Returns|Yields|Raises|Attributes):\s*$')

COMPLIANT_SOURCE = '''"""
Module summary
Описание модуля
"""


class Sample:
    """
    Class summary
    Описание класса
    """

    def method(self, value: int) -> int:
        """
        Method summary
        Описание метода

        Args:
            value: Any number
        Returns:
            int: The same number
        """
        return value
'''

BROKEN_SOURCE = '''"""Module summary only in English"""


def no_docstring(value: int) -> int:
    return value


def english_only(value: int) -> int:
    """
    Only English
    """
    return value


def not_on_its_own_line(value: int) -> int:
    """Summary / Описание"""
    return value


def no_hints(value):
    """
    Summary
    Описание
    """
    return value


def blank_between_sections(value: int) -> int:
    """
    Summary
    Описание

    Args:
        value: Any number

    Returns:
        int: The same number
    """
    return value
'''


def find_problems(source: str) -> list[str]:
    """
    Find the places of a source text that break the docstring and type hint rules
    Находит места исходного текста, нарушающие правила docstring и аннотаций типов

    Args:
        source: Python source text

    Returns:
        list[str]: One line per problem: 'name (line N): what is wrong'
    """
    tree = ast.parse(source)
    problems: list[str] = []
    methods = {id(item) for node in ast.walk(tree) if isinstance(node, ast.ClassDef) for item in node.body}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        name = getattr(node, 'name', '<module>')
        where = f'{name} (line {getattr(node, "lineno", 1)})'
        docstring = ast.get_docstring(node, clean=False)
        if docstring is None:
            problems.append(f'{where}: no docstring')
        else:
            if not docstring.startswith('\n'):
                problems.append(f'{where}: the docstring does not start on its own line')
            if not CYRILLIC.search(docstring):
                problems.append(f'{where}: the docstring has no Russian text')
            if has_blank_line_between_sections(docstring):
                problems.append(f'{where}: blank line between the docstring sections')
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and lacks_type_hints(node, id(node) in methods):
            problems.append(f'{where}: missing type hints')
    return problems


def has_blank_line_between_sections(docstring: str) -> bool:
    """
    Check whether a blank line separates two Google sections (only the first section follows a blank line)
    Проверяет, отделены ли две секции Google пустой строкой (пустая строка нужна только перед первой секцией)

    Args:
        docstring: Docstring text

    Returns:
        bool: True if a section header other than the first one follows a blank line
    """
    lines = docstring.split('\n')
    seen_section = False
    for index, line in enumerate(lines):
        if SECTION.match(line):
            if seen_section and not lines[index - 1].strip():
                return True
            seen_section = True
    return False


def lacks_type_hints(node: ast.FunctionDef | ast.AsyncFunctionDef, in_class: bool) -> bool:
    """
    Check whether a function lacks the hint of a parameter or of the return value (self and cls need none)
    Проверяет, нет ли у функции аннотации параметра или возвращаемого значения (self и cls не нужны)

    Args:
        node: Function definition
        in_class: True if the function is defined directly in a class body

    Returns:
        bool: True if something is not annotated
    """
    args = node.args
    positional = args.posonlyargs + args.args
    is_static = any(isinstance(item, ast.Name) and item.id == 'staticmethod' for item in node.decorator_list)
    if in_class and not is_static and positional and positional[0].arg in ('self', 'cls'):
        positional = positional[1:]
    every_arg = positional + args.kwonlyargs + [item for item in (args.vararg, args.kwarg) if item is not None]
    return node.returns is None or any(item.annotation is None for item in every_arg)


@pytest.mark.parametrize('path', sorted(SOURCE_DIR.rglob('*.py')),
                         ids=lambda path: path.relative_to(SOURCE_DIR).as_posix())
def test_application_code_follows_the_docstring_style(path: Path) -> None:
    """
    Test that every module, class and function of the application code is documented in both languages and typed
    Проверяет, что каждый модуль, класс и функция кода приложения описаны на двух языках и снабжены типами
    """
    problems = find_problems(path.read_text(encoding='utf-8'))
    assert not problems, f'{path.relative_to(SOURCE_DIR).as_posix()}:\n' + '\n'.join(problems)


def test_the_checker_accepts_a_compliant_source() -> None:
    """
    Test that a source that follows the rules has no problems
    Проверяет, что у исходного текста, соответствующего правилам, нет замечаний
    """
    assert not find_problems(COMPLIANT_SOURCE)


def test_the_checker_reports_every_kind_of_problem() -> None:
    """
    Test that each broken rule is reported: no docstring, no Russian, not on its own line, no hints, blank lines
    Проверяет, что каждое нарушенное правило замечено: нет docstring, нет русского, не на своей строке, нет аннотаций,
    пустые строки
    """
    problems = find_problems(BROKEN_SOURCE)
    expected = [
        '<module> (line 1): the docstring does not start on its own line',
        '<module> (line 1): the docstring has no Russian text',
        'no_docstring (line 4): no docstring',
        'english_only (line 8): the docstring has no Russian text',
        'not_on_its_own_line (line 15): the docstring does not start on its own line',
        'no_hints (line 20): missing type hints',
        'blank_between_sections (line 28): blank line between the docstring sections',
    ]
    assert sorted(problems) == sorted(expected)
