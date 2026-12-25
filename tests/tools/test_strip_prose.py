"""Hermetic tests for ``tools/strip_prose.py`` (code-halving plan S4)."""

from __future__ import annotations

import ast
import importlib.util
import sys
import textwrap
from pathlib import Path

import black
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MODULE_PATH = _REPO_ROOT / "tools" / "strip_prose.py"


def _load_strip_prose_module():
    spec = importlib.util.spec_from_file_location("strip_prose", _MODULE_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


sp = _load_strip_prose_module()


def _strip(source: str) -> str:
    return sp.strip_source(textwrap.dedent(source).lstrip("\n"))


def _roundtrip(source: str) -> str:
    """Strip, assert AST equivalence and idempotence, return the stripped text."""
    original = textwrap.dedent(source).lstrip("\n")
    stripped = sp.strip_source(original)
    sp.verify_equivalent(original, stripped)
    assert sp.strip_source(stripped) == stripped, "second pass changed the file"
    return stripped


def test_docstring_keeps_only_the_first_line():
    stripped = _roundtrip('''
        """Summary line.

        Several paragraphs of rationale that cite a plan and a review round.
        """
        X = 1
        ''')
    assert stripped == '"""Summary line."""\nX = 1\n'


def test_docstring_opening_with_a_newline_uses_the_first_non_empty_line():
    stripped = _roundtrip('''
        def f():
            """
            Summary line.

            detail
            """
            return 1
        ''')
    assert '"""Summary line."""' in stripped
    assert "detail" not in stripped


def test_function_whose_body_is_only_a_docstring_keeps_a_valid_body():
    stripped = _roundtrip('''
        def f():
            """Only a docstring here.

            and prose
            """


        class C:
            """Only a docstring here too.

            and prose
            """
        ''')
    module = ast.parse(stripped)
    for node in ast.walk(module):
        if isinstance(node, ast.FunctionDef | ast.ClassDef):
            assert node.body, f"{node.name} lost its body"
    assert stripped.count('"""Only a docstring here.') == 1
    assert "and prose" not in stripped


def test_empty_docstring_degrades_to_an_empty_string_literal():
    stripped = _roundtrip('''
        def f():
            """

            """
        ''')
    assert ast.parse(stripped).body[0].body[0].value.value == ""  # type: ignore[attr-defined]


def test_docstring_containing_a_triple_quote_falls_back_to_repr():
    stripped = _roundtrip("""
        def f():
            '''A line with \\"\\"\\" inside.

            prose
            '''
            return 1
        """)
    doc = ast.get_docstring(ast.parse(stripped).body[0])  # type: ignore[arg-type]
    assert doc == 'A line with """ inside.'


def test_docstring_with_a_backslash_keeps_its_value_exactly():
    original = 'def f():\n    r"""Path C:\\\\x and more.\n\n    prose\n    """\n'
    before = ast.get_docstring(ast.parse(original).body[0])  # type: ignore[arg-type]
    assert before is not None and before.startswith("Path C:\\\\x and more.")
    stripped = sp.strip_source(original)
    sp.verify_equivalent(original, stripped)
    assert sp.strip_source(stripped) == stripped
    assert ast.get_docstring(ast.parse(stripped).body[0]) == "Path C:\\\\x and more."  # type: ignore[arg-type]
    assert "prose" not in stripped


@pytest.mark.parametrize(
    "first",
    [
        '"real persistence" (VER line 151-153) is a filesystem fact.',
        "``ObservationJournal`` terminates every row with ``\\n``.",
        'outcome (the module docstring\'s own "held runtime" wording)',
        '``optional_str``\'s "not isinstance(value, str)" branch',
        'a line that ends with a quote: "so"',
        "a line that ends with an apostrophe: 'so'",
        'a line with """ in it',
    ],
)
def test_the_emitted_literal_is_the_one_black_would_leave_alone(first):
    """strip and black must agree on the quote, or they rewrite each other forever."""
    literal = sp._literal(first)
    assert ast.literal_eval(literal) == first
    source = f"def f():\n    {literal}\n"
    blackened = black.format_str(source, mode=black.Mode())
    assert blackened == source, f"black rewrote {literal!r} to {blackened!r}"
    assert sp.strip_source(blackened) == blackened


def test_strip_and_black_settle_when_black_must_pad_a_trailing_quote():
    """First line ``'"'"``: black flips to ``"`` and pads the closing quote with a space."""
    source = 'def f():\n    """\'"\'"\n\n    more prose.\n    """\n'
    once = black.format_str(sp.strip_source(source), mode=black.Mode())
    twice = black.format_str(sp.strip_source(once), mode=black.Mode())
    assert twice == once
    assert sp.strip_source(once) == once
    sp.verify_equivalent(source, once)


def test_a_string_that_is_not_the_first_statement_is_untouched():
    stripped = _roundtrip('''
        X = 1
        """This looks like a docstring but is a bare expression.

        It keeps every line.
        """
        ''')
    assert "It keeps every line." in stripped


def test_multiline_strings_and_fstrings_in_code_are_untouched():
    stripped = _roundtrip('''
        """Doc.

        prose
        """
        TEMPLATE = """line one
        line two  # not a comment
        """
        NAME = "x"
        MESSAGE = f"""hello {NAME}
        second line
        """
        ''')
    assert "line two  # not a comment" in stripped
    assert "second line" in stripped
    assert "prose" not in stripped


def test_comment_only_lines_are_deleted_and_markers_are_kept():
    stripped = _roundtrip("""
        #!/usr/bin/env python3
        # -*- coding: utf-8 -*-
        # plain prose comment
        # noqa line kept
        # fmt: off
        X = [
            1,
            # prose inside brackets
            2,
        ]
        # fmt: on
        """)
    assert stripped.splitlines()[0] == "#!/usr/bin/env python3"
    assert "# -*- coding: utf-8 -*-" in stripped
    assert "# noqa line kept" in stripped
    assert "# fmt: off" in stripped
    assert "# fmt: on" in stripped
    assert "plain prose comment" not in stripped
    assert "prose inside brackets" not in stripped


def test_inline_comments_are_stripped_unless_they_carry_a_marker():
    stripped = _roundtrip("""
        import os  # noqa: F401
        X = 1  # trailing prose
        Y = 2  # type: int
        Z = 3  # pragma: no cover
        """)
    assert "import os  # noqa: F401" in stripped
    assert "Y = 2  # type: int" in stripped
    assert "Z = 3  # pragma: no cover" in stripped
    assert "X = 1\n" in stripped
    assert "trailing prose" not in stripped


def test_shebang_is_only_kept_on_the_first_line():
    stripped = _roundtrip("""
        X = 1
        #!not a shebang here
        Y = 2
        """)
    assert "not a shebang here" not in stripped


def test_non_ascii_lines_keep_their_code_intact():
    stripped = _roundtrip('''
        """한글 요약 줄.

        긴 설명 문단.
        """
        한글 = "값"  # 한글 주석
        X = {"키": "값"}  # noqa: E501 한글 마커 주석
        ''')
    assert '한글 = "값"\n' in stripped
    assert 'X = {"키": "값"}  # noqa: E501 한글 마커 주석' in stripped
    assert "긴 설명 문단." not in stripped
    assert '"""한글 요약 줄."""' in stripped


def test_comment_on_the_line_closing_a_multiline_docstring():
    stripped = _roundtrip('''
        def f():
            """Summary.

            prose
            """  # trailing prose
            return 1
        ''')
    assert '"""Summary."""' in stripped
    assert "trailing prose" not in stripped


def test_module_docstring_survives_a_bare_dunder_doc_read():
    source = textwrap.dedent('''
        """Tool summary.

        Long help text that argparse prints.
        """
        import argparse


        def main():
            return argparse.ArgumentParser(description=__doc__)
        ''').lstrip("\n")
    stripped = _roundtrip(source)
    assert "Long help text that argparse prints." in stripped


def test_named_docstring_survives_a_qualified_dunder_doc_read():
    stripped = _roundtrip('''
        """Module summary.

        module prose
        """


        def criterion():
            """Criterion summary.

            The wording below is the criterion itself.
            """


        def other():
            """Other summary.

            other prose
            """


        def read():
            return criterion.__doc__
        ''')
    assert "The wording below is the criterion itself." in stripped
    assert "other prose" not in stripped
    assert "module prose" not in stripped


@pytest.mark.parametrize(
    "read",
    [
        "self.__doc__",
        "cls.__doc__",
        'getattr(obj, "__doc__")',
        'hasattr(obj, "__doc__")',
    ],
)
def test_an_unresolvable_dunder_doc_read_keeps_every_docstring(read):
    """``self``/``cls``/``getattr`` name no definition in this file — keep all, conservatively."""
    stripped = _roundtrip(f'''
        """Module summary.

        module prose
        """


        class C:
            """Class summary.

            class prose
            """

            def read(self, obj=None, cls=None):
                return {read}
        ''')
    assert "module prose" in stripped
    assert "class prose" in stripped


def test_the_repos_own_per_line_directive_comment_survives():
    """``test_no_direct_core_calls.py`` refuses a direct call unless its line carries this."""
    marker = "# direct-core-call: sanctioned (determinism control)"
    stripped = _roundtrip(f"core.handle(event)  {marker}\n")
    assert marker in stripped


def test_a_safety_line_survives_both_as_its_own_line_and_inline():
    """The one durable «why»: one line, at the line it guards."""
    own_line = "# SAFETY: releasing an unprovable row lets the next OPEN send a duplicate (#1127)"
    inline = "# safety: mock balance lags the entry fill"
    stripped = _roundtrip(f"{own_line}\nrelease(row)  {inline}\n")
    assert own_line in stripped
    assert inline in stripped


@pytest.mark.parametrize(
    "source",
    [
        "# SAFETY: first line\n# second line\n",
        "# SAFETY: first line\n# second line\n# third line\n",
        "#: SAFETY: first line\n# second line\n",
    ],
)
def test_safety_comment_blocks_keep_every_continuation(source):
    assert _roundtrip(source) == source


@pytest.mark.parametrize(
    "separator",
    [
        "    # different indentation\n",
        "\n",
        "value = 1\n",
    ],
)
def test_safety_comment_blocks_end_at_the_next_boundary(separator):
    stripped = _roundtrip(f"# SAFETY: keep\n{separator}# remove\n")
    assert "# SAFETY: keep\n" in stripped
    assert "# remove" not in stripped


@pytest.mark.parametrize(
    "marker",
    [
        "# noqa: F401",
        "# type: int",
        "# pragma: no cover",
        "# fmt: off",
    ],
)
def test_other_comment_markers_do_not_start_a_safety_block(marker):
    stripped = _roundtrip(f"{marker}\n# ordinary prose\n")
    assert marker in stripped
    assert "ordinary prose" not in stripped


def test_an_inline_safety_comment_does_not_start_a_block():
    stripped = _roundtrip("value = 1  # SAFETY: keep\n# ordinary prose\n")
    assert "value = 1  # SAFETY: keep\n" in stripped
    assert "ordinary prose" not in stripped


_REFUSED_SOURCES = [
    pytest.param(
        '"""Summary.\n\nSAFETY: rationale\n"""\nvalue = 1  # prose\n', id="body"
    ),
    pytest.param(
        '"""Summary.\n\n# SAFETY: rationale\n"""\nvalue = 1  # prose\n',
        id="body-comment-marker",
    ),
    pytest.param(
        'def f():\n    """\n    SAFETY: rationale\n    more\n    """\n    return 1  # prose\n',
        id="summary-line-with-a-continuation",
    ),
]


@pytest.mark.parametrize("mode", ["--check", "--verify"])
@pytest.mark.parametrize("original", _REFUSED_SOURCES)
def test_docstring_safety_that_would_lose_a_line_is_refused(
    mode, original, tmp_path, capsys
):
    path = tmp_path / "tools" / "mod.py"
    path.parent.mkdir()
    path.write_bytes(original.encode())

    assert sp.main([mode, "--root", str(tmp_path), "tools/mod.py"]) == 3
    assert path.read_bytes() == original.encode()
    output = capsys.readouterr().err.splitlines()
    assert any("tools/mod.py" in line and "3" in line for line in output)


def test_a_summary_only_safety_docstring_is_not_refused(tmp_path, capsys):
    path = tmp_path / "tools" / "mod.py"
    path.parent.mkdir()
    original = '"""SAFETY: rationale"""\nvalue = 1\n'
    path.write_bytes(original.encode())

    assert sp.main(["--check", "--root", str(tmp_path), "tools/mod.py"]) == 0
    assert path.read_bytes() == original.encode()
    capsys.readouterr()


@pytest.mark.parametrize("original", _REFUSED_SOURCES)
def test_docstring_safety_makes_write_a_no_op(original, tmp_path, capsys):
    path = tmp_path / "tools" / "mod.py"
    path.parent.mkdir()
    path.write_bytes(original.encode())
    other = tmp_path / "tools" / "other.py"
    other_original = '"""Other.\n\nprose\n"""\n'
    other.write_bytes(other_original.encode())

    assert sp.main(["--write", "--root", str(tmp_path), "tools"]) == 3
    assert path.read_bytes() == original.encode()
    assert other.read_bytes() == other_original.encode()
    output = capsys.readouterr().err.splitlines()
    assert any("tools/mod.py" in line and "3" in line for line in output)


def test_verify_equivalent_rejects_a_change_outside_docstrings():
    before = 'def f():\n    """Doc."""\n    return 1\n'
    after = 'def f():\n    """Doc."""\n    return 2\n'
    with pytest.raises(sp.StripError):
        sp.verify_equivalent(before, after)


def test_verify_equivalent_accepts_a_docstring_only_change():
    before = 'def f():\n    """Doc.\n\n    prose\n    """\n    return 1\n'
    sp.verify_equivalent(before, sp.strip_source(before))


def test_forbidden_roots_are_never_selected(tmp_path):
    (tmp_path / "shared" / "decision" / "setups").mkdir(parents=True)
    witness = tmp_path / "shared" / "decision" / "setups" / "vwap_reversion.py"
    witness.write_text('"""Witness.\n\nprose\n"""\n', encoding="utf-8")
    (tmp_path / "tos" / "src").mkdir(parents=True)
    kernel = tmp_path / "tos" / "src" / "mod.py"
    kernel.write_text('"""Kernel.\n\nprose\n"""\n', encoding="utf-8")

    selected = sp.iter_files(["shared", "tos/src"], tmp_path)
    assert kernel in selected
    assert witness not in selected


def test_a_root_pointed_inside_shared_still_cannot_reach_the_b3_witness(
    tmp_path, capsys
):
    """``--root <repo>/shared decision`` must not make the witness in-scope (review MEDIUM-1)."""
    (tmp_path / "shared" / "decision" / "setups").mkdir(parents=True)
    witness = tmp_path / "shared" / "decision" / "setups" / "vwap_reversion.py"
    original = '"""Witness.\n\nprose\n"""\nX = 1  # prose\n'
    witness.write_text(original, encoding="utf-8")

    assert sp.iter_files(["decision"], tmp_path / "shared") == []
    assert sp.main(["--write", "--root", str(tmp_path / "shared"), "decision"]) == 2
    assert witness.read_text(encoding="utf-8") == original
    assert "no files in scope" in capsys.readouterr().err


def test_a_failing_file_makes_the_whole_write_a_no_op(tmp_path, capsys, monkeypatch):
    """One unverifiable file leaves the tree untouched (review LOW-1/LOW-2)."""
    (tmp_path / "tos" / "src").mkdir(parents=True)
    first = tmp_path / "tos" / "src" / "a_mod.py"
    second = tmp_path / "tos" / "src" / "b_mod.py"
    original = '"""Doc.\n\nprose\n"""\nX = 1\n'
    first.write_text(original, encoding="utf-8")
    second.write_text(original, encoding="utf-8")

    real_strip = sp.strip_source
    seen: list[str] = []

    def sabotaged(source: str) -> str:
        seen.append(source)
        if len(seen) > 2:
            return real_strip(source) + "\nY = 2\n"
        return real_strip(source)

    monkeypatch.setattr(sp, "strip_source", sabotaged)

    assert sp.main(["--write", "--root", str(tmp_path), "tos/src"]) == 2
    assert first.read_text(encoding="utf-8") == original
    assert second.read_text(encoding="utf-8") == original
    assert "FAIL tos/src/b_mod.py" in capsys.readouterr().err


def test_write_mode_rewrites_only_in_scope_files(tmp_path, capsys):
    (tmp_path / "tos" / "src").mkdir(parents=True)
    target = tmp_path / "tos" / "src" / "mod.py"
    target.write_text('"""Kernel.\n\nprose\n"""\nX = 1  # prose\n', encoding="utf-8")

    assert sp.main(["--check", "--root", str(tmp_path), "tos/src"]) == 1
    assert target.read_text(encoding="utf-8").count("prose") == 2

    assert sp.main(["--write", "--root", str(tmp_path), "tos/src"]) == 0
    assert target.read_text(encoding="utf-8") == '"""Kernel."""\nX = 1\n'

    assert sp.main(["--check", "--root", str(tmp_path), "tos/src"]) == 0
    assert sp.main(["--verify", "--root", str(tmp_path), "tos/src"]) == 0
    capsys.readouterr()


def test_real_scope_is_strippable_and_behaviour_preserving():
    """Every in-scope file parses, verifies and is idempotent -- no writes."""
    files = sp.iter_files(sp.DEFAULT_SCOPE, _REPO_ROOT)
    assert len(files) > 500, "the S4 scope should cover the tos trees"
    for path in files:
        source = path.read_bytes().decode("utf-8")
        stripped = sp.strip_source(source)
        sp.verify_equivalent(source, stripped)
        assert sp.strip_source(stripped) == stripped, path
