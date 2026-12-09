"""Unit and integration tests for Phase 2J+K GraphRules.

Covers L056, R401, R402, R404, collection metadata rules (L087, L088,
L096, L103-L105), and plugin/schema rules (L089, L090, L095).
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from apme_engine.engine.graph_builder import GraphBuilder
from apme_engine.engine.models import YAMLDict
from apme_engine.graph.content_graph import (
    ContentGraph,
    ContentNode,
    EdgeType,
    NodeIdentity,
    NodeScope,
    NodeType,
)
from apme_engine.graph.rules.L089_plugin_type_hints_graph import PluginTypeHintsGraphRule
from apme_engine.graph.rules.L090_plugin_file_size_graph import PluginFileSizeGraphRule
from apme_engine.graph.rules.L103_galaxy_changelog_graph import GalaxyChangelogGraphRule
from apme_engine.graph.rules.L104_galaxy_runtime_graph import GalaxyRuntimeGraphRule
from apme_engine.graph.rules.L105_galaxy_repository_graph import GalaxyRepositoryGraphRule


def _make_task(
    *,
    module: str = "debug",
    module_options: YAMLDict | None = None,
    file_path: str = "site.yml",
    line_start: int = 10,
    path: str = "site.yml/plays[0]/tasks[0]",
) -> tuple[ContentGraph, str]:
    """Build a minimal playbook -> play -> task graph.

    Args:
        module: Module name as authored in YAML (short or FQCN).
        module_options: Module argument mapping.
        file_path: Source file path.
        line_start: Starting line number.
        path: YAML path identity.

    Returns:
        Tuple of ``(graph, task_node_id)``.
    """
    g = ContentGraph()
    pb = ContentNode(
        identity=NodeIdentity(path="site.yml", node_type=NodeType.PLAYBOOK),
        file_path="site.yml",
        scope=NodeScope.OWNED,
    )
    play = ContentNode(
        identity=NodeIdentity(path="site.yml/plays[0]", node_type=NodeType.PLAY),
        file_path="site.yml",
        scope=NodeScope.OWNED,
    )
    task = ContentNode(
        identity=NodeIdentity(path=path, node_type=NodeType.TASK),
        file_path=file_path,
        line_start=line_start,
        module=module,
        module_options=module_options or {},
        scope=NodeScope.OWNED,
    )
    g.add_node(pb)
    g.add_node(play)
    g.add_node(task)
    g.add_edge(pb.node_id, play.node_id, EdgeType.CONTAINS)
    g.add_edge(play.node_id, task.node_id, EdgeType.CONTAINS)
    return g, task.node_id


def _playbook_node_id(g: ContentGraph) -> str:
    """Return the node_id of the first PLAYBOOK node.

    Args:
        g: ContentGraph to search.

    Returns:
        Node ID string.

    Raises:
        ValueError: If no PLAYBOOK node exists in the graph.
    """
    for node in g.nodes(NodeType.PLAYBOOK):
        return node.node_id
    raise ValueError("No PLAYBOOK node found")


def _make_collection(
    *,
    path: str = "mycollection/galaxy.yml",
    file_path: str = "mycollection/galaxy.yml",
    line_start: int = 1,
    collection_files: list[str] | None = None,
    collection_metadata: YAMLDict | None = None,
    collection_meta_runtime: YAMLDict | None = None,
) -> tuple[ContentGraph, str]:
    """Build a graph with a single owned COLLECTION node.

    Args:
        path: Node identity path.
        file_path: galaxy.yml path for location metadata.
        line_start: Starting line in ``file_path``.
        collection_files: Relative paths inside the collection.
        collection_metadata: Parsed galaxy.yml mapping.
        collection_meta_runtime: Parsed meta/runtime.yml mapping.

    Returns:
        Tuple of ``(graph, collection_node_id)``.
    """
    g = ContentGraph()
    node = ContentNode(
        identity=NodeIdentity(path=path, node_type=NodeType.COLLECTION),
        file_path=file_path,
        line_start=line_start,
        collection_files=list(collection_files or []),
        collection_metadata=dict(collection_metadata or {}),
        collection_meta_runtime=dict(collection_meta_runtime or {}),
        scope=NodeScope.OWNED,
    )
    g.add_node(node)
    return g, node.node_id


def _make_module(
    *,
    path: str = "plugins/modules/my_module.py",
    file_path: str = "plugins/modules/my_module.py",
    name: str = "ns.col.my_module",
    module_line_count: int = 100,
    module_functions_without_return_type: list[str] | None = None,
) -> tuple[ContentGraph, str]:
    """Build a graph with a single owned MODULE node.

    Args:
        path: Node identity path.
        file_path: Source file path.
        name: Module FQCN.
        module_line_count: Line count of the plugin file.
        module_functions_without_return_type: Functions missing return types.

    Returns:
        Tuple of ``(graph, module_node_id)``.
    """
    g = ContentGraph()
    node = ContentNode(
        identity=NodeIdentity(path=path, node_type=NodeType.MODULE),
        file_path=file_path,
        name=name,
        module_line_count=module_line_count,
        module_functions_without_return_type=list(module_functions_without_return_type or []),
        scope=NodeScope.OWNED,
    )
    g.add_node(node)
    return g, node.node_id


def _make_play(
    *,
    options: YAMLDict | None = None,
    file_path: str = "site.yml",
    line_start: int = 1,
) -> tuple[ContentGraph, str]:
    """Build a graph with a PLAYBOOK → PLAY, returning the play node id.

    Args:
        options: Play options dict.
        file_path: Source file path.
        line_start: Starting line number.

    Returns:
        Tuple of ``(graph, play_node_id)``.
    """
    g = ContentGraph()
    pb = ContentNode(
        identity=NodeIdentity(path=file_path, node_type=NodeType.PLAYBOOK),
        file_path=file_path,
        scope=NodeScope.OWNED,
    )
    play = ContentNode(
        identity=NodeIdentity(path=f"{file_path}/plays[0]", node_type=NodeType.PLAY),
        file_path=file_path,
        line_start=line_start,
        options=dict(options or {}),
        scope=NodeScope.OWNED,
    )
    g.add_node(pb)
    g.add_node(play)
    g.add_edge(pb.node_id, play.node_id, EdgeType.CONTAINS)
    return g, play.node_id


def _build_graph_from_collection(col_root: Path) -> ContentGraph:
    """Load a collection via model_loader and build a ContentGraph.

    Args:
        col_root: Path to the collection root on disk.

    Returns:
        ContentGraph with the collection node populated from disk.
    """
    from apme_engine.engine.model_loader import load_collection

    coll = load_collection(str(col_root), basedir=str(col_root.parent.parent), load_children=False)
    defs: dict[str, object] = {
        "root": {
            "definitions": {
                "collections": [coll],
            },
        },
    }
    builder = GraphBuilder(defs, {})
    return builder.build()


def _make_source_collection(tmp_path: Path, *, with_license: bool = True, with_changelog: bool = True) -> Path:
    """Create a minimal source-tree collection layout.

    Args:
        tmp_path: Pytest temporary directory fixture.
        with_license: Whether to include a LICENSE file.
        with_changelog: Whether to include a CHANGELOG file.

    Returns:
        Path to the collection root directory.
    """
    col_root = tmp_path / "testns" / "testcol"
    col_root.mkdir(parents=True)
    (col_root / "galaxy.yml").write_text(
        "namespace: testns\nname: testcol\nversion: 1.0.0\nrepository: https://github.com/example/testcol\n"
    )
    (col_root / "README.md").write_text("# Test Collection\n")
    if with_license:
        (col_root / "LICENSE").write_text("MIT\n")
    if with_changelog:
        (col_root / "CHANGELOG.md").write_text("# Changelog\n")
    (col_root / "meta").mkdir()
    (col_root / "meta" / "runtime.yml").write_text("requires_ansible: '>=2.14'\n")
    return col_root


def _make_role(
    *,
    name: str = "my_role",
    role_fqcn: str = "",
    file_path: str = "roles/my_role",
) -> tuple[ContentGraph, str]:
    """Build a graph with a single ROLE node.

    Args:
        name: Role display name.
        role_fqcn: Fully-qualified collection name for the role.
        file_path: File path for location metadata.

    Returns:
        Tuple of ``(graph, role_node_id)``.
    """
    g = ContentGraph()
    node = ContentNode(
        identity=NodeIdentity(path=file_path, node_type=NodeType.ROLE),
        file_path=file_path,
        name=name,
        role_fqcn=role_fqcn,
        scope=NodeScope.OWNED,
    )
    g.add_node(node)
    return g, node.node_id


def _make_play_with_tasks(
    *,
    play_vars: YAMLDict | None = None,
    play_no_log: bool | None = None,
    tasks: list[dict[str, object]] | None = None,
) -> tuple[ContentGraph, str]:
    """Build a playbook → play → tasks graph with play-level variables.

    Args:
        play_vars: Play-level ``vars:`` mapping.
        play_no_log: Play-level ``no_log`` setting.
        tasks: List of dicts with keys ``module``, ``module_options``,
            ``when_expr``, ``name``, ``variables``, and ``no_log``.

    Returns:
        Tuple of ``(graph, play_node_id)``.
    """
    g = ContentGraph()
    pb = ContentNode(
        identity=NodeIdentity(path="site.yml", node_type=NodeType.PLAYBOOK),
        file_path="site.yml",
        scope=NodeScope.OWNED,
    )
    play = ContentNode(
        identity=NodeIdentity(path="site.yml/plays[0]", node_type=NodeType.PLAY),
        file_path="site.yml",
        variables=dict(play_vars or {}),
        no_log=play_no_log,
        scope=NodeScope.OWNED,
    )
    g.add_node(pb)
    g.add_node(play)
    g.add_edge(pb.node_id, play.node_id, EdgeType.CONTAINS)

    for i, t in enumerate(tasks or []):
        mo = t.get("module_options", {})
        task = ContentNode(
            identity=NodeIdentity(
                path=f"site.yml/plays[0]/tasks[{i}]",
                node_type=NodeType.TASK,
            ),
            file_path="site.yml",
            line_start=10 + i * 5,
            module=str(t.get("module", "debug")),
            module_options=dict(mo) if isinstance(mo, dict) else {},
            name=str(t.get("name", "")),
            when_expr=cast("str | list[str] | None", t.get("when_expr")),
            variables=(
                cast(YAMLDict, dict(cast(dict[str, object], t["variables"])))
                if isinstance(t.get("variables"), dict)
                else {}
            ),
            no_log=cast("bool | None", t.get("no_log")),
            scope=NodeScope.OWNED,
        )
        g.add_node(task)
        g.add_edge(play.node_id, task.node_id, EdgeType.CONTAINS)

    return g, play.node_id


class TestGalaxyChangelogGraphRule:
    """Tests for L103 GalaxyChangelogGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> GalaxyChangelogGraphRule:
        """Create a rule instance.

        Returns:
            A GalaxyChangelogGraphRule.
        """
        return GalaxyChangelogGraphRule()

    def test_violation_without_changelog(self, rule: GalaxyChangelogGraphRule) -> None:
        """No CHANGELOG* → violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(collection_files=["galaxy.yml"])
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True

    def test_pass_with_changelog(self, rule: GalaxyChangelogGraphRule) -> None:
        """Root-level CHANGELOG.rst passes.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(collection_files=["CHANGELOG.rst"])
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_nested_changelog_does_not_satisfy(self, rule: GalaxyChangelogGraphRule) -> None:
        """``docs/CHANGELOG.md`` should not satisfy the root-level requirement.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(collection_files=["docs/CHANGELOG.md", "galaxy.yml"])
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True


class TestGalaxyRuntimeGraphRule:
    """Tests for L104 GalaxyRuntimeGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> GalaxyRuntimeGraphRule:
        """Create a rule instance.

        Returns:
            A GalaxyRuntimeGraphRule.
        """
        return GalaxyRuntimeGraphRule()

    def test_pass_meta_runtime_yml_path(self, rule: GalaxyRuntimeGraphRule) -> None:
        """Listed ``meta/runtime.yml`` passes.

        Args:
            rule: Rule instance under test.
        """
        for entry in ("meta/runtime.yml", "meta/runtime.yaml", r"meta\runtime.yml"):
            g, nid = _make_collection(collection_files=[entry])
            result = rule.process(g, nid)
            assert result is not None
            assert result.verdict is False, entry

    def test_nested_meta_runtime_does_not_satisfy(self, rule: GalaxyRuntimeGraphRule) -> None:
        """Nested ``vendor/ns/col/meta/runtime.yml`` is not the collection's own.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(collection_files=["vendor/ns/col/meta/runtime.yml"])
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True

    def test_violation_missing_runtime(self, rule: GalaxyRuntimeGraphRule) -> None:
        """No runtime file → violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(collection_files=["galaxy.yml", "plugins/modules/x.py"])
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True


class TestGalaxyRepositoryGraphRule:
    """Tests for L105 GalaxyRepositoryGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> GalaxyRepositoryGraphRule:
        """Create a rule instance.

        Returns:
            A GalaxyRepositoryGraphRule.
        """
        return GalaxyRepositoryGraphRule()

    def test_match_requires_metadata(self, rule: GalaxyRepositoryGraphRule) -> None:
        """Match when ``collection_metadata`` is non-empty.

        Args:
            rule: Rule instance under test.
        """
        g0, n0 = _make_collection(collection_metadata={})
        assert not rule.match(g0, n0)
        g1, n1 = _make_collection(collection_metadata={"namespace": "x"})
        assert rule.match(g1, n1)

    def test_violation_missing_repository(self, rule: GalaxyRepositoryGraphRule) -> None:
        """No repository key → violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(collection_metadata={"namespace": "ns", "name": "n"})
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True

    def test_violation_empty_repository(self, rule: GalaxyRepositoryGraphRule) -> None:
        """Empty string repository → violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(collection_metadata={"repository": "  "})
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True

    def test_pass_with_repository(self, rule: GalaxyRepositoryGraphRule) -> None:
        """Non-empty repository (flat galaxy.yml) → pass.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(
            collection_metadata={"repository": "https://github.com/org/repo"},
        )
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_pass_manifest_json_repository(self, rule: GalaxyRepositoryGraphRule) -> None:
        """Non-empty repository inside MANIFEST.json ``collection_info`` → pass.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(
            collection_metadata={
                "collection_info": {
                    "namespace": "ns",
                    "name": "col",
                    "repository": "https://github.com/ns/col",
                },
            },
        )
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_violation_manifest_json_missing_repository(self, rule: GalaxyRepositoryGraphRule) -> None:
        """MANIFEST.json ``collection_info`` without ``repository`` → violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_collection(
            collection_metadata={
                "collection_info": {"namespace": "ns", "name": "col"},
            },
        )
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True


class TestPluginTypeHintsGraphRule:
    """Tests for L089 PluginTypeHintsGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> PluginTypeHintsGraphRule:
        """Create a rule instance.

        Returns:
            A PluginTypeHintsGraphRule.
        """
        return PluginTypeHintsGraphRule()

    def test_match_requires_module_with_missing_hints(self, rule: PluginTypeHintsGraphRule) -> None:
        """Match only MODULE nodes with functions missing return types.

        Args:
            rule: Rule instance under test.
        """
        g_ok, nid_ok = _make_module(module_functions_without_return_type=[])
        assert not rule.match(g_ok, nid_ok)

        g_bad, nid_bad = _make_module(module_functions_without_return_type=["run"])
        assert rule.match(g_bad, nid_bad)

    def test_task_not_matched(self, rule: PluginTypeHintsGraphRule) -> None:
        """TASK nodes are not matched.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task()
        assert not rule.match(g, nid)

    def test_violation_missing_hints(self, rule: PluginTypeHintsGraphRule) -> None:
        """Functions without return type hints → violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_module(module_functions_without_return_type=["run", "execute"])
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True
        assert result.detail is not None
        funcs = result.detail["functions"]
        assert isinstance(funcs, list)
        assert "run" in funcs
        assert "execute" in funcs

    def test_pass_all_hints_present(self, rule: PluginTypeHintsGraphRule) -> None:
        """All functions have return type hints → pass (verdict False).

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_module(module_functions_without_return_type=[])
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False


class TestPluginFileSizeGraphRule:
    """Tests for L090 PluginFileSizeGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> PluginFileSizeGraphRule:
        """Create a rule instance.

        Returns:
            A PluginFileSizeGraphRule.
        """
        return PluginFileSizeGraphRule()

    def test_match_requires_module_with_lines(self, rule: PluginFileSizeGraphRule) -> None:
        """Match only MODULE nodes with positive line count.

        Args:
            rule: Rule instance under test.
        """
        g0, nid0 = _make_module(module_line_count=0)
        assert not rule.match(g0, nid0)

        g1, nid1 = _make_module(module_line_count=100)
        assert rule.match(g1, nid1)

    def test_violation_large_file(self, rule: PluginFileSizeGraphRule) -> None:
        """File exceeding 500 lines → violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_module(module_line_count=750)
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True
        assert result.detail is not None
        assert result.detail["line_count"] == 750

    def test_pass_small_file(self, rule: PluginFileSizeGraphRule) -> None:
        """File under 500 lines → pass.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_module(module_line_count=200)
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_pass_at_threshold(self, rule: PluginFileSizeGraphRule) -> None:
        """File at exactly 500 lines → pass.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_module(module_line_count=500)
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_task_not_matched(self, rule: PluginFileSizeGraphRule) -> None:
        """TASK nodes are not matched.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task()
        assert not rule.match(g, nid)
