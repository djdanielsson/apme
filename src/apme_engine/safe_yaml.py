"""Bounded YAML loading for repository-controlled input."""

from __future__ import annotations

from typing import IO, cast

import yaml
from yaml.composer import ComposerError
from yaml.constructor import ConstructorError
from yaml.events import AliasEvent
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

YamlStream = str | bytes | IO[str] | IO[bytes]


class BoundedYAMLError(yaml.YAMLError):
    """Raised when YAML input exceeds size, node, merge, or nesting limits."""


class BoundedLoader(yaml.SafeLoader):
    """SafeLoader that charges nodes and nesting before allocating them.

    Uses the pure-Python composer so every node and alias passes through the
    budget check before it is allocated.

    Attributes:
        MAX_BYTES: Default maximum input source size in bytes.
        MAX_NODES: Default maximum composed nodes per document.
        MAX_DEPTH: Default maximum nesting depth per document.
        MAX_FLATTENS: Default maximum mapping merge-flattening operations.
        MAX_MERGE_ENTRIES: Default maximum merged mapping entries added.
        MAX_EXPANDED_NODES: Default maximum effective nodes expanded by aliases.
    """

    MAX_BYTES = 2 * 1024 * 1024
    MAX_NODES = 100_000
    MAX_DEPTH = 128
    MAX_FLATTENS = 10_000
    MAX_MERGE_ENTRIES = 100_000
    MAX_EXPANDED_NODES = 200_000

    def __init__(
        self,
        stream: YamlStream,
        *,
        max_bytes: int | None = None,
        max_nodes: int | None = None,
        max_depth: int | None = None,
    ) -> None:
        """Initialize per-document traversal limits.

        Args:
            stream: YAML stream or text.
            max_bytes: Optional input size allowance override.
            max_nodes: Optional node allowance override.
            max_depth: Optional nesting allowance override.

        Raises:
            BoundedYAMLError: If the source exceeds the byte limit or is not text.
        """
        byte_limit = self.MAX_BYTES if max_bytes is None else max_bytes
        if isinstance(stream, (str, bytes)):
            source: str | bytes = stream
        else:
            source = stream.read(byte_limit + 1)
        if isinstance(source, bytes):
            if len(source) > byte_limit:
                raise BoundedYAMLError("YAML source exceeds size limit")
        elif isinstance(source, str):
            if len(source) > byte_limit or len(source.encode("utf-8")) > byte_limit:
                raise BoundedYAMLError("YAML source exceeds size limit")
        else:
            raise BoundedYAMLError("Unsupported YAML input type")
        super().__init__(source)
        self._node_count = 0
        self._depth = 0
        self._max_nodes = self.MAX_NODES if max_nodes is None else max_nodes
        self._max_depth = self.MAX_DEPTH if max_depth is None else max_depth
        self._flatten_calls = 0
        self._merge_entries = 0
        self._flattened: set[int] = set()
        self._expanded_nodes = 0
        self._node_sizes: dict[int, int] = {}
        self._size_stack: set[int] = set()

    def _node_size(self, node: yaml.Node) -> int:
        """Estimate the expanded size of a node, detecting alias cycles.

        Args:
            node: YAML node to measure.

        Returns:
            Number of effective nodes when alias references are expanded,
            capped just above the configured budget.

        Raises:
            BoundedYAMLError: If the node graph contains a recursive alias.
        """
        node_id = id(node)
        cached = self._node_sizes.get(node_id)
        if cached is not None:
            return cached
        if node_id in self._size_stack:
            raise BoundedYAMLError("Recursive YAML alias is not supported")
        self._size_stack.add(node_id)
        try:
            size = 1
            if isinstance(node, MappingNode):
                for key, value in node.value:
                    size += self._node_size(key) + self._node_size(value)
                    if size > self.MAX_EXPANDED_NODES:
                        size = self.MAX_EXPANDED_NODES + 1
                        break
            elif isinstance(node, SequenceNode):
                for child in node.value:
                    size += self._node_size(child)
                    if size > self.MAX_EXPANDED_NODES:
                        size = self.MAX_EXPANDED_NODES + 1
                        break
            elif not isinstance(node, ScalarNode):
                size = self.MAX_EXPANDED_NODES + 1
        finally:
            self._size_stack.remove(node_id)
        self._node_sizes[node_id] = size
        return size

    def _charge_alias(self, node: yaml.Node) -> None:
        """Charge an alias occurrence by its expanded node size.

        Args:
            node: Anchored node referenced by the alias.

        Raises:
            BoundedYAMLError: If total alias expansion exceeds the budget.
        """
        self._expanded_nodes += self._node_size(node)
        if self._expanded_nodes > self.MAX_EXPANDED_NODES:
            raise BoundedYAMLError("YAML alias expansion exceeds assessment limits")

    def compose_node(self, parent: yaml.Node | None, index: int) -> yaml.Node:
        """Charge one node and nesting level before composing children.

        Args:
            parent: Parent YAML node.
            index: Mapping key or sequence offset supplied by PyYAML.

        Returns:
            Composed YAML node.

        Raises:
            BoundedYAMLError: If the document exceeds its node, depth, or alias
                expansion budget.
            ComposerError: If an alias references an undefined anchor.
        """
        if self.check_event(AliasEvent):
            event = self.get_event()  # type: ignore[no-untyped-call]
            anchor = event.anchor
            if anchor not in self.anchors:
                raise ComposerError(None, None, f"found undefined alias {anchor!r}", event.start_mark)
            node = self.anchors[anchor]
            self._node_count += 1
            if self._node_count > self._max_nodes:
                raise BoundedYAMLError("YAML document exceeds assessment limits")
            self._charge_alias(node)
            return node
        self._node_count += 1
        if self._node_count > self._max_nodes or self._depth >= self._max_depth:
            raise BoundedYAMLError("YAML document exceeds assessment limits")
        self._depth += 1
        try:
            return cast(yaml.Node, super().compose_node(parent, index))
        finally:
            self._depth -= 1

    def _charge_merge(self, entries: int) -> None:
        """Charge expanded merge entries against the document budget.

        Args:
            entries: Number of mapping entries appended by a merge.

        Raises:
            BoundedYAMLError: If merged entries exceed the document budget.
        """
        self._merge_entries += entries
        if self._merge_entries > self.MAX_MERGE_ENTRIES:
            raise BoundedYAMLError("YAML merge expansion exceeds assessment limits")

    def flatten_mapping(self, node: MappingNode) -> None:
        """Flatten merge keys once per node with bounded entry expansion.

        Args:
            node: Mapping node whose merge aliases are expanded.

        Raises:
            BoundedYAMLError: If flattening exceeds its operation or entry budget.
            ConstructorError: If a merge value is not a mapping or sequence.
        """
        node_id = id(node)
        if node_id in self._flattened:
            return
        self._flattened.add(node_id)
        self._flatten_calls += 1
        if self._flatten_calls > self.MAX_FLATTENS:
            raise BoundedYAMLError("YAML merge expansion exceeds assessment limits")

        merge: list[tuple[yaml.Node, yaml.Node]] = []
        index = 0
        while index < len(node.value):
            key_node, value_node = node.value[index]
            if key_node.tag == "tag:yaml.org,2002:merge":
                del node.value[index]
                if isinstance(value_node, MappingNode):
                    self.flatten_mapping(value_node)
                    self._charge_merge(len(value_node.value))
                    merge.extend(value_node.value)
                elif isinstance(value_node, SequenceNode):
                    submerge: list[list[tuple[yaml.Node, yaml.Node]]] = []
                    for subnode in value_node.value:
                        if not isinstance(subnode, MappingNode):
                            raise ConstructorError(
                                "while constructing a mapping",
                                node.start_mark,
                                f"expected a mapping for merging, but found {subnode.id}",
                                subnode.start_mark,
                            )
                        self.flatten_mapping(subnode)
                        self._charge_merge(len(subnode.value))
                        submerge.append(subnode.value)
                    submerge.reverse()
                    for value in submerge:
                        merge.extend(value)
                else:
                    raise ConstructorError(
                        "while constructing a mapping",
                        node.start_mark,
                        f"expected a mapping or list of mappings for merging, but found {value_node.id}",
                        value_node.start_mark,
                    )
            elif key_node.tag == "tag:yaml.org,2002:value":
                key_node.tag = "tag:yaml.org,2002:str"
                index += 1
            else:
                index += 1
        if merge:
            self._charge_merge(len(merge))
            node.value = merge + node.value


def _validate_loaded_graph(root: object) -> None:
    """Reject recursive aliases and oversized alias-expanded structures.

    Args:
        root: Parsed Python object graph.

    Raises:
        BoundedYAMLError: If the graph contains a cycle or expands past the
            alias-expansion budget.
    """
    stack: list[tuple[object, bool]] = [(root, False)]
    active: set[int] = set()
    expanded = 0
    while stack:
        value, exiting = stack.pop()
        if isinstance(value, (dict, list, set, frozenset, tuple)):
            value_id = id(value)
            if exiting:
                active.discard(value_id)
                continue
            if value_id in active:
                raise BoundedYAMLError("Recursive YAML alias is not supported")
            expanded += 1
            if expanded > BoundedLoader.MAX_EXPANDED_NODES:
                raise BoundedYAMLError("YAML alias expansion exceeds assessment limits")
            active.add(value_id)
            stack.append((value, True))
            if isinstance(value, dict):
                for key, child in value.items():
                    stack.append((child, False))
                    stack.append((key, False))
            else:
                stack.extend((child, False) for child in value)


def safe_load_bounded(
    stream: YamlStream,
    *,
    max_bytes: int = BoundedLoader.MAX_BYTES,
    max_nodes: int | None = None,
    max_depth: int | None = None,
) -> object:
    """Parse one YAML document with byte, node, merge, and depth limits.

    Args:
        stream: Text, bytes, or readable stream containing one YAML document.
        max_bytes: Maximum input size in bytes.
        max_nodes: Optional node allowance override.
        max_depth: Optional nesting allowance override.

    Returns:
        Parsed YAML value.
    """
    loader = BoundedLoader(stream, max_bytes=max_bytes, max_nodes=max_nodes, max_depth=max_depth)
    try:
        result = loader.get_single_data()
    finally:
        loader.dispose()
    _validate_loaded_graph(result)
    return result
