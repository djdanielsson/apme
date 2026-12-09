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
from apme_engine.graph.rules.L080_internal_var_prefix_graph import InternalVarPrefixGraphRule
from apme_engine.graph.rules.L081_numbered_names_graph import NumberedNamesGraphRule
from apme_engine.graph.rules.L083_hardcoded_group_graph import HardcodedGroupGraphRule
from apme_engine.graph.rules.L085_role_path_include_graph import RolePathIncludeGraphRule
from apme_engine.graph.rules.M030_broken_conditional_expressions_graph import (
    HAS_JINJA,
    BrokenConditionalExpressionsGraphRule,
)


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


class TestInternalVarPrefixGraphRule:
    """Tests for L080 InternalVarPrefixGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> InternalVarPrefixGraphRule:
        """Create a rule instance.

        Returns:
            An InternalVarPrefixGraphRule.
        """
        return InternalVarPrefixGraphRule()

    def test_violation_unprefixed_var_in_role(self, rule: InternalVarPrefixGraphRule) -> None:
        """set_fact with unprefixed key in role triggers violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.set_fact",
            module_options={"temp_value": "something"},
            file_path="roles/myrole/tasks/main.yml",
        )
        assert rule.match(g, nid)
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True
        assert result.detail is not None
        variables = result.detail["variables"]
        assert isinstance(variables, list)
        assert "temp_value" in variables

    def test_pass_double_underscore_prefixed_var(self, rule: InternalVarPrefixGraphRule) -> None:
        """set_fact with double-underscore-prefixed key passes.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.set_fact",
            module_options={"__temp_value": "something"},
            file_path="roles/myrole/tasks/main.yml",
        )
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_pass_single_underscore_prefixed_var(self, rule: InternalVarPrefixGraphRule) -> None:
        """set_fact with single-underscore-prefixed key also passes.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.set_fact",
            module_options={"_temp_value": "something"},
            file_path="roles/myrole/tasks/main.yml",
        )
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_cacheable_key_ignored(self, rule: InternalVarPrefixGraphRule) -> None:
        """The ``cacheable`` key is always allowed.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.set_fact",
            module_options={"cacheable": True},
            file_path="roles/myrole/tasks/main.yml",
        )
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_not_matched_outside_role(self, rule: InternalVarPrefixGraphRule) -> None:
        """set_fact outside roles/ is not matched.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.set_fact",
            module_options={"temp_value": "something"},
            file_path="playbooks/site.yml",
        )
        assert not rule.match(g, nid)


class TestNumberedNamesGraphRule:
    """Tests for L081 NumberedNamesGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> NumberedNamesGraphRule:
        """Create a rule instance.

        Returns:
            A NumberedNamesGraphRule.
        """
        return NumberedNamesGraphRule()

    def test_violation_numbered_file(self, rule: NumberedNamesGraphRule) -> None:
        """File named ``01_setup.yml`` triggers violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(file_path="roles/myrole/tasks/01_setup.yml")
        assert rule.match(g, nid)
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True
        assert result.detail is not None
        assert result.detail["filename"] == "01_setup.yml"

    def test_violation_dash_separator(self, rule: NumberedNamesGraphRule) -> None:
        """File named ``02-main.yml`` triggers violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(file_path="playbooks/02-main.yml")
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True

    def test_pass_descriptive_name(self, rule: NumberedNamesGraphRule) -> None:
        """Descriptive file name without leading digits passes.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(file_path="playbooks/setup.yml")
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_pass_version_prefix(self, rule: NumberedNamesGraphRule) -> None:
        """Name like ``v1_setup.yml`` does not start with digit+separator.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(file_path="playbooks/v1_setup.yml")
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False


class TestHardcodedGroupGraphRule:
    """Tests for L083 HardcodedGroupGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> HardcodedGroupGraphRule:
        """Create a rule instance.

        Returns:
            A HardcodedGroupGraphRule.
        """
        return HardcodedGroupGraphRule()

    def test_violation_hardcoded_group_in_role(self, rule: HardcodedGroupGraphRule) -> None:
        """Hardcoded ``groups['db_servers']`` in a role triggers violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(file_path="roles/myrole/tasks/main.yml")
        node = g.get_node(nid)
        assert node is not None
        node.yaml_lines = "- name: Check group\n  when: inventory_hostname in groups['db_servers']\n"
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True
        assert result.detail is not None
        groups = result.detail["found_groups"]
        assert isinstance(groups, list)
        assert "db_servers" in groups

    def test_pass_variable_group(self, rule: HardcodedGroupGraphRule) -> None:
        """Variable reference ``groups[target_group]`` passes (no quotes).

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(file_path="roles/myrole/tasks/main.yml")
        node = g.get_node(nid)
        assert node is not None
        node.yaml_lines = "- name: Check group\n  when: inventory_hostname in groups[target_group]\n"
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_pass_outside_role(self, rule: HardcodedGroupGraphRule) -> None:
        """Hardcoded groups outside roles/ passes.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(file_path="playbooks/site.yml")
        node = g.get_node(nid)
        assert node is not None
        node.yaml_lines = "- name: Check group\n  when: groups['db_servers']\n"
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_all_ungrouped_filtered(self, rule: HardcodedGroupGraphRule) -> None:
        """``groups['all']`` and ``groups['ungrouped']`` are filtered out.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(file_path="roles/myrole/tasks/main.yml")
        node = g.get_node(nid)
        assert node is not None
        node.yaml_lines = "- name: Check\n  when: groups['all'] and groups['ungrouped']\n"
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False


class TestRolePathIncludeGraphRule:
    """Tests for L085 RolePathIncludeGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> RolePathIncludeGraphRule:
        """Create a rule instance.

        Returns:
            A RolePathIncludeGraphRule.
        """
        return RolePathIncludeGraphRule()

    def test_violation_jinja_without_role_path(self, rule: RolePathIncludeGraphRule) -> None:
        """Include path with Jinja but no ``role_path`` triggers violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.include_vars",
            module_options={"file": "{{ platform }}/vars.yml"},
            file_path="roles/myrole/tasks/main.yml",
        )
        assert rule.match(g, nid)
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True
        assert result.detail is not None
        assert result.detail["include_path"] == "{{ platform }}/vars.yml"

    def test_pass_with_role_path(self, rule: RolePathIncludeGraphRule) -> None:
        """Include path containing ``role_path`` passes.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.include_vars",
            module_options={"file": "{{ role_path }}/vars/{{ platform }}.yml"},
            file_path="roles/myrole/tasks/main.yml",
        )
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_pass_static_path(self, rule: RolePathIncludeGraphRule) -> None:
        """Static include path (no Jinja) passes.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.include_tasks",
            module_options={"file": "tasks/setup.yml"},
            file_path="roles/myrole/tasks/main.yml",
        )
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_not_matched_outside_role(self, rule: RolePathIncludeGraphRule) -> None:
        """include_vars outside roles/ is not matched.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task(
            module="ansible.builtin.include_vars",
            module_options={"file": "{{ platform }}/vars.yml"},
            file_path="playbooks/site.yml",
        )
        assert not rule.match(g, nid)


class TestBrokenConditionalExpressionsGraphRule:
    """Tests for M030 BrokenConditionalExpressionsGraphRule."""

    @pytest.fixture  # type: ignore[untyped-decorator]
    def rule(self) -> BrokenConditionalExpressionsGraphRule:
        """Create a rule instance.

        Returns:
            A BrokenConditionalExpressionsGraphRule.
        """
        return BrokenConditionalExpressionsGraphRule()

    @pytest.mark.skipif(not HAS_JINJA, reason="jinja2 not installed")  # type: ignore[untyped-decorator]
    def test_violation_broken_when(self, rule: BrokenConditionalExpressionsGraphRule) -> None:
        """Unmatched parenthesis in ``when`` triggers violation.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task()
        node = g.get_node(nid)
        assert node is not None
        node.when_expr = "result.rc == 0 and ("
        assert rule.match(g, nid)
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is True
        assert result.detail is not None
        assert "broken_conditions" in result.detail

    @pytest.mark.skipif(not HAS_JINJA, reason="jinja2 not installed")  # type: ignore[untyped-decorator]
    def test_pass_valid_when(self, rule: BrokenConditionalExpressionsGraphRule) -> None:
        """Valid Jinja2 ``when`` expression passes.

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task()
        node = g.get_node(nid)
        assert node is not None
        node.when_expr = "result.rc == 0"
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    @pytest.mark.skipif(not HAS_JINJA, reason="jinja2 not installed")  # type: ignore[untyped-decorator]
    def test_pass_no_when(self, rule: BrokenConditionalExpressionsGraphRule) -> None:
        """Task without ``when`` passes (empty scoped list).

        Args:
            rule: Rule instance under test.
        """
        g, nid = _make_task()
        result = rule.process(g, nid)
        assert result is not None
        assert result.verdict is False

    def test_not_matched_without_jinja(self, rule: BrokenConditionalExpressionsGraphRule) -> None:
        """Without Jinja2, ``match`` always returns False.

        Args:
            rule: Rule instance under test.
        """
        if HAS_JINJA:
            pytest.skip("jinja2 is installed; cannot test HAS_JINJA=False path")
        g, nid = _make_task()
        assert not rule.match(g, nid)
