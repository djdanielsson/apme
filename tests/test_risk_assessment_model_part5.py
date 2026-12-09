"""Unit tests for RAMClient risk assessment model loading, search, and index persistence."""

from __future__ import annotations

import os
from pathlib import Path
from typing import cast
from unittest.mock import patch

from apme_engine.engine.findings import Findings
from apme_engine.engine.models import (
    Collection,
    Module,
    ObjectList,
    Role,
    Task,
    TaskFile,
    YAMLDict,
)
from apme_engine.engine.risk_assessment_model import (
    RAMClient,
)


def _make_module(
    name: str = "mymod",
    fqcn: str = "ns.coll.mymod",
    defined_in: str = "lib/mymod.py",
    collection: str = "ns.coll",
) -> Module:
    """Build a minimal Module for registrar and search tests.

    Args:
        name: Short module name.
        fqcn: Fully qualified module name.
        defined_in: Path where the module is defined.
        collection: Collection the module belongs to.

    Returns:
        Configured Module instance.
    """
    mod = Module(name=name, fqcn=fqcn, collection=collection, defined_in=defined_in)
    mod.key = "module collection:" + collection + "#module:" + fqcn
    return mod


def _make_role(
    name: str = "myrole",
    fqcn: str = "ns.coll.myrole",
    defined_in: str = "roles/myrole",
    collection: str = "ns.coll",
) -> Role:
    """Build a minimal Role for registrar and search tests.

    Args:
        name: Role name.
        fqcn: Fully qualified role name.
        defined_in: Path where the role is defined.
        collection: Collection the role belongs to.

    Returns:
        Configured Role instance.
    """
    role = Role(name=name, fqcn=fqcn, defined_in=defined_in, collection=collection)
    role.key = "role collection:" + collection + "#role:" + fqcn
    return role


def _make_taskfile(taskfile_key: str = "taskfile collection:ns.coll#taskfile:tasks/main.yml") -> TaskFile:
    """Build a minimal TaskFile with the given key.

    Args:
        taskfile_key: Full taskfile key string.

    Returns:
        Configured TaskFile instance.
    """
    taskfile = TaskFile(name="main.yml", defined_in="tasks/main.yml", key=taskfile_key)
    return taskfile


def _make_task(
    task_key: str = "task collection:ns.coll#task:[0]",
    task_name: str = "do thing",
    executable: str = "ns.coll.mymod",
    executable_type: str = "Module",
    defined_in: str = "tasks/main.yml",
) -> Task:
    """Build a minimal Task for search tests.

    Args:
        task_key: Full task key string.
        task_name: Human-readable task name.
        executable: Executable reference (module/role/taskfile).
        executable_type: One of Module, Role, TaskFile, or unknown.
        defined_in: Path where the task is defined.

    Returns:
        Configured Task instance.
    """
    task = Task(name=task_name, executable=executable, executable_type=executable_type, defined_in=defined_in)
    task.key = task_key
    return task


def _make_collection(collection_name: str = "ns.coll") -> Collection:
    """Build a minimal Collection with the given name.

    Args:
        collection_name: Collection name.

    Returns:
        Configured Collection instance.
    """
    coll = Collection(name=collection_name)
    coll.key = "collection collection:" + collection_name
    return coll


def _make_findings(
    type_name: str = "collection",
    target_name: str = "ns.coll",
    version: str = "1.0.0",
    hash_value: str = "abc123",
) -> Findings:
    """Build Findings with standard metadata and empty definitions.

    Args:
        type_name: Load type string.
        target_name: Target name string.
        version: Target version string.
        hash_value: Target content hash string.

    Returns:
        Findings instance with metadata set.
    """
    meta: YAMLDict = {"type": type_name, "name": target_name, "version": version, "hash": hash_value}
    return Findings(metadata=meta, root_definitions=cast(YAMLDict, {"definitions": {}, "mappings": {}}))


def _make_client(root: Path) -> RAMClient:
    """Build a RAMClient rooted at the given directory.

    Args:
        root: Root directory for RAM data files.

    Returns:
        RAMClient with empty indices.
    """
    return RAMClient(root_dir=str(root))


def test_search_task_load_not_findings(tmp_path: Path) -> None:
    """Task searches skip non-Findings loads gracefully.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    client = _make_client(tmp_path)
    info = cast(YAMLDict, {"type": "collection", "name": "ns.coll", "version": "1", "hash": "h"})
    with (
        patch("apme_engine.engine.risk_assessment_model.os.path.exists") as mock_exists,
        patch("apme_engine.engine.risk_assessment_model.Findings.load") as mock_load,
    ):
        mock_exists.return_value = True
        mock_load.return_value = None
        assert client.search_task("whatever", is_key=True, content_info=info) == []


def test_search_findings_version_filter_returns_match(tmp_path: Path) -> None:
    """Version-filtered searches return the row with the matching version.

    Guards the ``target_version`` comparison: the path version must be
    compared against the requested version, not the target name, so a
    filtered search finds its row while other versions are skipped.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    client = _make_client(tmp_path)
    path = os.path.join(str(tmp_path), "collections", "findings", "ns.coll", "1.0", "h", "findings.json")
    other = os.path.join(str(tmp_path), "collections", "findings", "ns.coll", "2.0", "h2", "findings.json")
    client._findings_json_list_cache = [path, other]
    findings = _make_findings(version="1.0")
    with (
        patch("apme_engine.engine.risk_assessment_model.os.path.exists") as mock_exists,
        patch("apme_engine.engine.risk_assessment_model.RAMClient._load_findings") as mock_load,
    ):
        mock_exists.side_effect = lambda p: bool(p)
        mock_load.return_value = findings
        result = client._search_findings("ns.coll", "1.0")
    assert result is findings
    assert mock_load.call_args[0][0] == path


def test_search_findings_skips_short_path(tmp_path: Path) -> None:
    """Findings paths too short to index into are skipped, not crashed on.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    client = _make_client(tmp_path)
    client._findings_json_list_cache = ["short.json"]
    with (
        patch("apme_engine.engine.risk_assessment_model.os.path.exists") as mock_exists,
        patch("apme_engine.engine.risk_assessment_model.RAMClient._load_findings") as mock_load,
    ):
        mock_exists.side_effect = lambda p: bool(p)
        mock_load.return_value = None
        assert client._search_findings("ns.coll", "*") is None
    assert mock_load.call_count == 0


def test_get_object_by_key_skips_short_path(tmp_path: Path) -> None:
    """Object JSON paths too short to index into are skipped, not crashed on.

    Args:
        tmp_path: Pytest temporary directory fixture.
    """
    client = _make_client(tmp_path)
    mod = _make_module()
    obj_list = ObjectList(items=[mod])
    obj_list.update_dict()
    with (
        patch("apme_engine.engine.risk_assessment_model.safe_glob") as mock_glob,
        patch("apme_engine.engine.risk_assessment_model.ObjectList.from_json") as mock_from,
    ):
        # Short enough (< 6 segments) to hit the guard, but shaped so the
        # version sort key derivation does not crash first.
        mock_glob.side_effect = lambda pattern: ["findings/n/1"] if "collections" in str(pattern) else []
        mock_from.return_value = obj_list
        assert client.get_object_by_key(mod.key) is None
