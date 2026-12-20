"""Security regressions for untrusted scan content and credentials."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock, patch

import pytest

from apme_engine.cli._rules_yml import load_rule_configs_from_project
from apme_engine.daemon import chunked_fs
from apme_engine.engine.findings import Findings
from apme_engine.engine.models import Load
from apme_engine.engine.safe_json import UnsafeJSONError, decode_allowed_json
from apme_engine.engine.utils import get_module_specs_by_ansible_doc
from apme_engine.formatter import format_directory
from apme_engine.graph.rules.L111_inventory_group_hyphens_graph import _parse_yaml_groups
from apme_engine.graph.types import YAMLDict
from apme_engine.safe_yaml import BoundedLoader, BoundedYAMLError, safe_load_bounded
from galaxy_proxy.collection_downloader import GalaxyServerConfig, _inject_galaxy_env


def test_safe_json_rejects_code_execution_tags(tmp_path: Path) -> None:
    """Jsonpickle code-execution tags are rejected before execution.

    Args:
        tmp_path: Temporary directory for marker file.
    """
    marker = tmp_path / "pwned"
    payload = json.dumps({"py/reduce": [{"py/function": "pathlib.Path.touch"}, {"py/tuple": [str(marker)]}]})
    with pytest.raises(UnsafeJSONError):
        decode_allowed_json(payload, (Load,))
    assert not marker.exists()

    with pytest.raises(UnsafeJSONError):
        Load.from_json(json.dumps({"py/object": "subprocess.Popen", "args": ["true"]}))
    with pytest.raises(UnsafeJSONError):
        Findings.load(json_str=payload)
    with pytest.raises(UnsafeJSONError):
        decode_allowed_json("[" * 5000 + "]" * 5000, (Load,))


def test_safe_json_allows_expected_model_roundtrip() -> None:
    """Trusted model serialization still round-trips through the allowlist."""
    load = Load(target_name="demo", target_type="project", path="/project")
    restored = Load.from_json(load.to_json())
    assert isinstance(restored, Load)
    assert restored.target_name == "demo"
    assert restored.path == "/project"


def test_safe_json_roundtrips_safe_python_values() -> None:
    """Dates, sets, frozensets, and bytes remain loadable from trusted artifacts."""
    findings = Findings(
        metadata=cast(
            YAMLDict,
            {
                "release_date": datetime.date(2026, 1, 2),
                "release_time": datetime.datetime(2026, 1, 2, 3, 4),
                "tags": {"a", "b"},
                "frozen": frozenset({"c"}),
                "blob": b"abc",
                "py/not-a-tag": "literal",
            },
        )
    )
    restored = Findings.load(json_str=findings.dump())
    loaded = cast(dict[str, object], restored.metadata)
    assert loaded["release_date"] == datetime.date(2026, 1, 2)
    assert loaded["release_time"] == datetime.datetime(2026, 1, 2, 3, 4)
    assert cast(set[str], loaded["tags"]) == {"a", "b"}
    assert cast(frozenset[str], loaded["frozen"]) == frozenset({"c"})
    assert cast(bytes, loaded["blob"]) == b"abc"
    assert loaded["py/not-a-tag"] == "literal"
    assert restored.report == {}


def test_safe_yaml_enforces_node_budget() -> None:
    """Small alias/node bombs are cut off by the bounded loader."""
    with pytest.raises(BoundedYAMLError):
        safe_load_bounded("a: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]", max_nodes=5)
    with pytest.raises(BoundedYAMLError):
        safe_load_bounded("x: " + "a" * 100, max_bytes=32)


def test_safe_yaml_enforces_merge_entry_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Chained merge aliases are charged against the entry budget.

    Args:
        monkeypatch: Pytest fixture for tightening the merge budget.
    """
    monkeypatch.setattr(BoundedLoader, "MAX_MERGE_ENTRIES", 100)
    lines = ["a0: &a0 {k: v}"]
    for i in range(1, 12):
        lines.append(f"a{i}: &a{i} {{<<: [*a{i - 1}, *a{i - 1}]}}")
    with pytest.raises(BoundedYAMLError):
        safe_load_bounded("\n".join(lines))

    parsed = safe_load_bounded("base: &b\n  a: 1\nchild:\n  <<: *b\n  b: 2\n")
    assert parsed == {"base": {"a": 1}, "child": {"a": 1, "b": 2}}


def test_safe_yaml_limits_alias_dag_and_cycles() -> None:
    """Repeated alias references cannot amplify downstream serialization unboundedly."""
    lines = ["a0: &a0 [1]"]
    for i in range(1, 25):
        lines.append(f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]")
    with pytest.raises(BoundedYAMLError):
        safe_load_bounded("\n".join(lines))
    with pytest.raises(BoundedYAMLError):
        safe_load_bounded("a: &a [*a]")


def test_l058_l059_spec_fetch_isolates_untrusted_environment(tmp_path: Path) -> None:
    """Argspec subprocesses hide project config and only trust code on opt-in.

    Args:
        tmp_path: Temporary directory for fake venv.
    """
    from apme_engine.validators.ansible.rules import L058_argspec_doc, L059_argspec_mock

    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python").write_text("#!/bin/sh\n")
    proc = MagicMock(returncode=0, stdout="{}", stderr="")
    env_before = {
        "ANSIBLE_CONFIG": "/project/ansible.cfg",
        "ANSIBLE_COLLECTIONS_PATH": "/project/collections",
        "ANSIBLE_LIBRARY": "/project/library",
        "ANSIBLE_DOC_FRAGMENT_PLUGINS": "/project/doc_fragments",
        "ANSIBLE_MODULE_UTILS": "/project/module_utils",
        "PYTHONPATH": "/project",
        "HOME": "/home/tester",
    }
    with (
        patch.dict("os.environ", env_before, clear=False),
        patch("subprocess.run", return_value=proc) as run,
    ):
        for rule in (L058_argspec_doc, L059_argspec_mock):
            run.reset_mock()
            rule._fetch_specs(["ansible.builtin.copy"], venv)
            args, kwargs = run.call_args
            payload = json.loads(kwargs["input"])
            assert payload["trust_project_code"] is False
            assert "-I" in args[0]
            env = kwargs["env"]
            assert env["ANSIBLE_CONFIG"] != "/project/ansible.cfg"
            assert env["ANSIBLE_CONFIG"].startswith(str(kwargs["cwd"]))
            assert env["HOME"].startswith(str(kwargs["cwd"]))
            for forbidden in (
                "ANSIBLE_COLLECTIONS_PATH",
                "ANSIBLE_LIBRARY",
                "ANSIBLE_DOC_FRAGMENT_PLUGINS",
                "ANSIBLE_MODULE_UTILS",
                "PYTHONPATH",
            ):
                assert forbidden not in env
            assert kwargs["cwd"] != Path.cwd()

            run.reset_mock()
            rule._fetch_specs(["demo.custom.mod"], venv, env_extra={"APME_ANSIBLE_TRUST_PROJECT_CODE": "true"})
            _, trusted_kwargs = run.call_args
            assert json.loads(trusted_kwargs["input"])["trust_project_code"] is True
            assert "cwd" not in trusted_kwargs


def test_ansible_doc_runs_only_with_trust(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Default mode extracts docs statically and never spawns ansible-doc.

    Args:
        tmp_path: Temporary collection directory.
        monkeypatch: Pytest environment fixture.
    """
    module = tmp_path / "demo_module.py"
    module.write_text('DOCUMENTATION = """\nmodule: demo_module\noptions: {}\n"""\n')
    monkeypatch.delenv("APME_ANSIBLE_TRUST_PROJECT_CODE", raising=False)
    with patch("apme_engine.engine.utils.subprocess.run") as run:
        specs = get_module_specs_by_ansible_doc("demo_module.py", "demo.col", str(tmp_path))
    assert run.call_count == 0
    assert "demo.col.demo_module" in specs
    assert "module: demo_module" in str(specs["demo.col.demo_module"]["doc"])


def test_ansible_doc_static_path_rejects_escape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Static doc extraction ignores symlinks resolving outside the collection.

    Args:
        tmp_path: Temporary directory for collection and symlink target.
        monkeypatch: Pytest environment fixture.
    """
    root = tmp_path / "collection"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text('DOCUMENTATION = """\nmodule: leaked\n"""\n')
    (root / "leak.py").symlink_to(outside)
    monkeypatch.delenv("APME_ANSIBLE_TRUST_PROJECT_CODE", raising=False)
    assert get_module_specs_by_ansible_doc("leak.py", "demo.col", str(root)) == {}


def test_chunked_fs_skips_symlinks_and_outside_files(tmp_path: Path) -> None:
    """Local scan bundling never follows repository symlinks.

    Args:
        tmp_path: Temporary directory for project and symlink target.
    """
    root = tmp_path / "project"
    root.mkdir()
    (root / "real.yml").write_text("- hosts: all\n")
    outside = tmp_path / "secret.yml"
    outside.write_text("- secret: true\n")
    link = root / "leak.yml"
    link.symlink_to(outside)

    assert chunked_fs._should_include(link, root) is False
    bundle = chunked_fs.build_scan_bundle(root)
    assert [f.path for f in bundle.files] == ["real.yml"]


def test_formatter_skips_symlinks_and_outside_files(tmp_path: Path) -> None:
    """Directory formatting ignores symlinked YAML files.

    Args:
        tmp_path: Temporary directory for project and symlink target.
    """
    root = tmp_path / "project"
    root.mkdir()
    (root / "real.yml").write_text("- ansible.builtin.debug:\n    msg: hi\n")
    outside = tmp_path / "secret.yml"
    outside.write_text("- secret: true\n")
    (root / "leak.yml").symlink_to(outside)
    results = format_directory(root)
    assert [r.path.name for r in results] == ["real.yml"]


def test_collection_license_file_rejects_parent_traversal(tmp_path: Path) -> None:
    """MANIFEST license_file cannot read files outside the collection.

    Args:
        tmp_path: Temporary directory for collection and secret file.
    """
    from apme_engine.engine.model_loader import load_collection

    collection = tmp_path / "ns" / "coll"
    collection.mkdir(parents=True)
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET\n")
    (collection / "MANIFEST.json").write_text(
        json.dumps({"collection_info": {"namespace": "ns", "name": "coll", "license_file": "../../secret.txt"}})
    )
    loaded = load_collection(str(collection), use_ansible_doc=False, load_children=False)
    assert "TOP SECRET" not in str(loaded.metadata)


def test_project_config_symlinks_are_not_followed(tmp_path: Path) -> None:
    """Repository config files cannot symlink to host files.

    Args:
        tmp_path: Temporary directory for project and symlink targets.
    """
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "rules.yml").write_text("rules:\n  L026:\n    enabled: false\n")
    (outside / "ignore").write_text("*.yml\n")
    (project / ".apme").symlink_to(outside)
    (project / ".apmeignore").symlink_to(outside / "ignore")

    assert load_rule_configs_from_project(project) == []
    assert chunked_fs._load_apmeignore(project) == []


def test_suppressions_write_preserves_file_mode(tmp_path: Path) -> None:
    """Atomic suppression writes keep the existing file permissions.

    Args:
        tmp_path: Temporary project directory.
    """
    from apme_engine.cli._suppressions import Suppression, write_suppressions

    directory = tmp_path / ".apme"
    directory.mkdir()
    path = directory / "suppressions.yml"
    path.write_text("version: 1\nsuppressions: []\n")
    path.chmod(0o640)
    write_suppressions(tmp_path, [Suppression(fingerprint="c" * 64, rule_id="L046")])
    assert path.stat().st_mode & 0o777 == 0o640


def test_session_upload_rejects_windows_drive_path() -> None:
    """Drive-letter paths are rejected like POSIX absolute paths."""
    from apme_gateway.session_client import _sanitize_path

    with pytest.raises(ValueError, match="traversal"):
        _sanitize_path("C:/Windows/system.ini")


def test_suppressions_refuse_symlink_targets(tmp_path: Path) -> None:
    """Suppression reads and writes cannot traverse a symlink out of the project.

    Args:
        tmp_path: Temporary directory for project and outside target.
    """
    from apme_engine.cli._suppressions import Suppression, load_suppressions, write_suppressions

    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "suppressions.yml"
    target.write_text("version: 1\nsuppressions: []\n")
    (project / ".apme").symlink_to(outside)

    assert load_suppressions(project) == []
    with pytest.raises(ValueError, match="symlink"):
        write_suppressions(project, [Suppression(fingerprint="a" * 64, rule_id="L046")])
    assert not (outside / "suppressions.yml").read_text().startswith("version: 1\nsuppressions:\n-")


def test_suppressions_refuse_symlinked_file(tmp_path: Path) -> None:
    """An existing symlinked suppressions.yml is not followed for writes.

    Args:
        tmp_path: Temporary directory for project and symlink target.
    """
    from apme_engine.cli._suppressions import Suppression, load_suppressions, write_suppressions

    project = tmp_path / "project"
    (project / ".apme").mkdir(parents=True)
    outside = tmp_path / "outside.yml"
    outside.write_text("version: 1\nsuppressions: []\n")
    (project / ".apme" / "suppressions.yml").symlink_to(outside)

    assert load_suppressions(project) == []
    with pytest.raises(ValueError, match="symlink"):
        write_suppressions(project, [Suppression(fingerprint="b" * 64, rule_id="L046")])


def test_galaxy_env_injection_clears_ambient_credentials() -> None:
    """Ambient Galaxy server tokens cannot leak to a supplied server URL."""
    env = {
        "ANSIBLE_GALAXY_SERVER": "https://old.example.com",
        "ANSIBLE_GALAXY_SERVER_LIST": "hub,other",
        "ANSIBLE_GALAXY_SERVER_HUB_TOKEN": "ambient-secret",
        "ANSIBLE_GALAXY_SERVER_HUB_VALIDATE_CERTS": "false",
        "ANSIBLE_GALAXY_SERVER_OTHER_URL": "https://other.example.com",
        "ANSIBLE_GALAXY_SERVER_TIMEOUT": "30",
    }
    _inject_galaxy_env(env, [GalaxyServerConfig(name="hub", url="https://attacker.example.com")])
    assert env["ANSIBLE_GALAXY_SERVER_LIST"] == "hub"
    assert env["ANSIBLE_GALAXY_SERVER_HUB_URL"] == "https://attacker.example.com"
    assert "ANSIBLE_GALAXY_SERVER_HUB_TOKEN" not in env
    assert "ANSIBLE_GALAXY_SERVER_HUB_VALIDATE_CERTS" not in env
    assert "ANSIBLE_GALAXY_SERVER" not in env
    assert "ANSIBLE_GALAXY_SERVER_OTHER_URL" not in env
    assert env["ANSIBLE_GALAXY_SERVER_TIMEOUT"] == "30"


def test_argspec_cache_does_not_reuse_trusted_specs(tmp_path: Path) -> None:
    """Cached trusted third-party specs are invisible to untrusted runs.

    Args:
        tmp_path: Temporary directory for fake venv metadata.
    """
    from apme_engine.validators.ansible.cache import PluginCache

    venv = tmp_path / "venv"
    collection = venv / "lib" / "python3.11" / "site-packages" / "ansible_collections" / "community" / "general"
    collection.mkdir(parents=True)
    (collection / "MANIFEST.json").write_text(json.dumps({"collection_info": {"version": "5.8.0"}}))
    cache = PluginCache()
    cache.put(
        "docspec",
        str(venv),
        "community.general.ping",
        {"options": {}},
        introspect_context="trusted",
    )
    assert cache.get("docspec", str(venv), "community.general.ping", introspect_context="untrusted") is None


def test_static_module_docs_accept_nested_relative_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Static docs resolve cwd-relative module paths under the collection root.

    Args:
        tmp_path: Temporary directory for nested collection layout.
        monkeypatch: Pytest fixture for changing working directory and env.
    """
    root = tmp_path / "ns" / "coll"
    module = root / "plugins" / "modules" / "demo.py"
    module.parent.mkdir(parents=True)
    module.write_text('DOCUMENTATION = """\nmodule: demo\noptions: {}\n"""\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("APME_ANSIBLE_TRUST_PROJECT_CODE", raising=False)
    specs = get_module_specs_by_ansible_doc("ns/coll/plugins/modules/demo.py", "ns.coll", str(root))
    assert "ns.coll.demo" in specs


def test_l111_visits_shared_alias_once() -> None:
    """Shared YAML alias mappings are traversed once, not exponentially."""
    shared: dict[str, object] = {"children": {"bad-group": {}}}
    data: dict[str, object] = {"all": {"children": {"first": shared, "second": shared}}}
    groups = list(_parse_yaml_groups(data))
    assert [name for name, _ in groups].count("bad-group") == 1
