"""The committed research tenant trees are exactly «the shipped tree plus the overlay»."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT_DIR = _REPO_ROOT / "scripts" / "tos"
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import render_research_tenant_trees as rrt  # noqa: E402

_LIST = _REPO_ROOT / rrt.DEFAULT_LIST
_COMMITTED_ROOT = _LIST.parent


@pytest.fixture(scope="module")
def spec() -> rrt.ResearchTrees:
    return rrt.load_trees(_LIST)


def test_the_committed_trees_are_the_render(spec: rrt.ResearchTrees) -> None:
    """손으로 고친 사본도, 출하 트리가 바뀐 뒤 다시 렌더하지 않은 사본도 여기서 걸린다."""
    assert rrt.check(spec, committed_root=_COMMITTED_ROOT) == []


def test_a_research_tree_differs_from_its_shipped_tree_only_by_the_overlay(
    spec: rrt.ResearchTrees,
) -> None:
    """연구 트리는 «출하 트리 + 선언한 블록» 이다 — 규칙도 필드도 수량 도출도 같아야 한다."""
    for tree in spec.trees:
        base = rrt.base_tree(spec, tree)
        committed = _COMMITTED_ROOT / tree.name
        shipped = set(rrt.relative_files(base)) - set(spec.omit)
        edited = {spec.overlay.file, rrt.RENDER_MANIFEST_NAME}

        assert set(rrt.relative_files(committed)) == shipped
        for rel in sorted(shipped - edited):
            assert (committed / rel).read_bytes() == (base / rel).read_bytes()
        assert (committed / rrt.RENDER_MANIFEST_NAME).read_text(encoding="utf-8") == (
            (base / rrt.RENDER_MANIFEST_NAME)
            .read_text(encoding="utf-8")
            .replace(f'tree_id: "{base.name}"', f'tree_id: "{tree.name}"', 1)
        )
        assert (committed / spec.overlay.file).read_text(encoding="utf-8") == (
            (base / spec.overlay.file).read_text(encoding="utf-8").rstrip("\n")
            + "\n\n"
            + spec.overlay.append.strip("\n")
            + "\n"
        )


def test_the_overlay_turns_the_position_context_on(spec: rrt.ResearchTrees) -> None:
    """이 블록이 연구용 체결 모델이 도는 조건이다 — 꺼지면 점검이 모델 자체를 거부한다."""
    added = yaml.safe_load(spec.overlay.append)

    assert added["position_context"]["enabled"] is True
    for tree in spec.trees:
        document = yaml.safe_load(
            (_COMMITTED_ROOT / tree.name / spec.overlay.file).read_text(
                encoding="utf-8"
            )
        )
        assert document["position_context"] == added["position_context"]


@pytest.mark.parametrize(
    ("omitted", "why"),
    [
        ("release.yaml", "핀을 들고 있으면 지문을 재도출하는 PR 마다 이 사본이 낡는다"),
        ("README.md", "출하 트리의 README 는 자기를 출하 tenant 로 소개한다"),
    ],
)
def test_a_research_tree_drops_the_declared_files(
    spec: rrt.ResearchTrees, omitted: str, why: str
) -> None:
    assert omitted in spec.omit, why
    for tree in spec.trees:
        assert not (_COMMITTED_ROOT / tree.name / omitted).exists(), why
    assert (_COMMITTED_ROOT / "README.md").is_file()


def test_a_research_tree_names_itself_in_its_render_manifest(
    spec: rrt.ResearchTrees,
) -> None:
    """리플레이가 찍는 이름이자 점검이 잎 저장소 경로를 잇는 값이다 (#1512)."""
    for tree in spec.trees:
        manifest = yaml.safe_load(
            (_COMMITTED_ROOT / tree.name / rrt.RENDER_MANIFEST_NAME).read_text(
                encoding="utf-8"
            )
        )
        assert manifest["tree_id"] == tree.name
        base = rrt.base_tree(spec, tree)
        shipped = yaml.safe_load(
            (base / rrt.RENDER_MANIFEST_NAME).read_text(encoding="utf-8")
        )
        assert shipped["tree_id"] == base.name


def test_host_tool_state_in_a_base_tree_is_neither_copied_nor_reported(
    spec: rrt.ResearchTrees, tmp_path: Path
) -> None:
    """호스트에만 있는 `.omc/` 는 트리 내용이 아니다 — 읽으면 복사된다 (#1209 · #1512)."""
    base = tmp_path / "config" / "tos_runtime" / "cp3-setup-d-long"
    (base / ".omc" / "state").mkdir(parents=True)
    (base / ".omc" / "state" / "notes.json").write_text("{}", encoding="utf-8")
    (base / spec.overlay.file).write_text("engine: {}\n", encoding="utf-8")
    (base / rrt.RENDER_MANIFEST_NAME).write_text(
        'tree_id: "cp3-setup-d-long"\n', encoding="utf-8"
    )
    tree = rrt.ResearchTree(
        name="cp3-research-d-long", base="config/tos_runtime/cp3-setup-d-long"
    )
    spec_without_omits = spec.model_copy(update={"omit": ()})

    out = rrt.render_tree(
        spec_without_omits, tree, tmp_path / "out", repo_root=tmp_path
    )

    assert ".omc/state/notes.json" not in rrt.relative_files(base)
    assert not (out / ".omc").exists()
    assert set(rrt.relative_files(out)) == {spec.overlay.file, rrt.RENDER_MANIFEST_NAME}


def test_an_omitted_file_the_base_does_not_hold_is_refused(
    spec: rrt.ResearchTrees, tmp_path: Path
) -> None:
    """오타 난 omit 는 빼려던 파일을 조용히 싣는다."""
    base = tmp_path / "base"
    base.mkdir()
    (base / spec.overlay.file).write_text("engine: {}\n", encoding="utf-8")
    (base / rrt.RENDER_MANIFEST_NAME).write_text('tree_id: "base"\n', encoding="utf-8")
    tree = rrt.ResearchTree(name="cp3-research-d-typo", base="base")

    with pytest.raises(rrt.RenderError):
        rrt.render_tree(
            spec.model_copy(update={"omit": ("relase.yaml",)}),
            tree,
            tmp_path / "out",
            repo_root=tmp_path,
        )


def test_the_research_trees_are_outside_every_shipped_tree_glob(
    spec: rrt.ResearchTrees,
) -> None:
    """출하 트리를 훑는 글롭이 연구 트리를 집으면 재도출·골든·계좌 위험이 함께 끌려온다."""
    import tools.tos_cp3.export_symbols as export_symbols
    import tools.tos_cp3.perf as perf
    import tools.tos_merge_main as merge_main
    import tools.tos_redigest as redigest

    committed = {(_COMMITTED_ROOT / tree.name) for tree in spec.trees}
    globbed = {
        path.parent if path.name == "release.yaml" else path
        for glob in (redigest.RELEASE_GLOB, merge_main.RELEASE_GLOB)
        for path in _REPO_ROOT.glob(glob)
    }
    globbed |= {
        path
        for glob in (perf.TENANT_TREE_GLOB, export_symbols.TENANT_TREE_GLOB_ALL)
        for path in (_REPO_ROOT / "config" / "tos_runtime").glob(glob)
    }

    assert committed and not (committed & globbed)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("base", "../outside"),
        ("base", "config/tos_research_tenants/other"),
        ("name", "cp3-setup-d-long"),
    ],
)
def test_a_declaration_that_would_copy_the_wrong_tree_is_refused(
    spec: rrt.ResearchTrees, tmp_path: Path, field: str, value: str
) -> None:
    """체크아웃 밖 · 사본의 사본 · 출하 이름을 쓴 선언은 렌더 전에 거부된다.

    세 자리 모두 오버레이 파일을 갖춰 둔다 — 안 그러면 «그 파일이 없다» 가 대신 거부해
    여기서 재는 가드가 꺼져도 시험이 통과한다.
    """
    repo = tmp_path / "repo"
    for rel in (
        "config/tos_runtime/cp3-setup-d-long",
        "config/tos_research_tenants/other",
    ):
        (repo / rel).mkdir(parents=True)
        (repo / rel / spec.overlay.file).write_text("engine: {}\n", encoding="utf-8")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / spec.overlay.file).write_text(
        "engine: {}\n", encoding="utf-8"
    )

    document = yaml.safe_load(_LIST.read_text(encoding="utf-8"))
    document["trees"] = [{**document["trees"][0], field: value}]
    path = repo / rrt.DEFAULT_LIST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(document), encoding="utf-8")

    with pytest.raises(rrt.RenderError):
        rrt.load_trees(path, repo_root=repo)


def test_an_overlay_the_base_already_declares_is_refused(
    spec: rrt.ResearchTrees, tmp_path: Path
) -> None:
    """같은 키가 한 문서에 두 번 들어가면 YAML 이 하나를 조용히 버린다."""
    base = tmp_path / "base"
    base.mkdir()
    (base / spec.overlay.file).write_text(spec.overlay.append, encoding="utf-8")
    tree = rrt.ResearchTree(name="cp3-research-d-dup", base="base")

    with pytest.raises(rrt.RenderError):
        rrt.render_tree(spec, tree, tmp_path / "out", repo_root=tmp_path)
