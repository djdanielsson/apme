"""Shared builders for graph-rule test fixtures.

Many graph-rule tests hand-build the same ``site.yml`` playbook → play →
task skeleton, which the thermo-nuclear review flagged as copy-pasted
boilerplate across ~20 test modules. These builders keep the per-test
fields explicit while removing the repeated ``ContentNode``/``NodeIdentity``/
``NodeScope`` scaffolding.

New tests should prefer these helpers; existing tests can migrate
incrementally.
"""

from __future__ import annotations

from apme_engine.graph.content_graph import (
    ContentGraph,
    ContentNode,
    EdgeType,
    NodeIdentity,
    NodeScope,
    NodeType,
)

__all__ = [
    "build_play_task_graph",
    "play_node",
    "playbook_node",
    "task_node",
]


def playbook_node(
    path: str = "site.yml",
    *,
    file_path: str = "site.yml",
    **kwargs: object,
) -> ContentNode:
    """Build a playbook node with the standard identity/scope defaults."""
    return ContentNode(
        identity=NodeIdentity(path=path, node_type=NodeType.PLAYBOOK),
        file_path=file_path,
        scope=NodeScope.OWNED,
        **kwargs,  # type: ignore[arg-type]
    )


def play_node(
    index: int = 0,
    *,
    path: str | None = None,
    file_path: str = "site.yml",
    **kwargs: object,
) -> ContentNode:
    """Build a play node under ``site.yml`` (``plays[index]`` by default)."""
    return ContentNode(
        identity=NodeIdentity(
            path=path or f"site.yml/plays[{index}]",
            node_type=NodeType.PLAY,
        ),
        file_path=file_path,
        scope=NodeScope.OWNED,
        **kwargs,  # type: ignore[arg-type]
    )


def task_node(
    index: int = 0,
    *,
    play_index: int = 0,
    path: str | None = None,
    file_path: str = "site.yml",
    **kwargs: object,
) -> ContentNode:
    """Build a task node under ``site.yml/plays[play_index]``."""
    return ContentNode(
        identity=NodeIdentity(
            path=path or f"site.yml/plays[{play_index}]/tasks[{index}]",
            node_type=NodeType.TASK,
        ),
        file_path=file_path,
        scope=NodeScope.OWNED,
        **kwargs,  # type: ignore[arg-type]
    )


def build_play_task_graph(
    *,
    file_path: str = "site.yml",
    task_kwargs: dict[str, object] | None = None,
) -> tuple[ContentGraph, str]:
    """Build the common playbook → play → task graph and return (graph, task_id)."""
    graph = ContentGraph()
    playbook = playbook_node()
    play = play_node()
    task = task_node(file_path=file_path, **(task_kwargs or {}))
    graph.add_node(playbook)
    graph.add_node(play)
    graph.add_node(task)
    graph.add_edge(playbook.node_id, play.node_id, EdgeType.CONTAINS)
    graph.add_edge(play.node_id, task.node_id, EdgeType.CONTAINS)
    return graph, task.node_id
