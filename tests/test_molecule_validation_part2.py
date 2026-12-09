"""Behavioral coverage for automatic Molecule L115-L119 validation."""

from pathlib import Path
from unittest.mock import patch

import pytest

from apme.v1 import common_pb2, validate_pb2
from apme_engine.daemon.native_validator_server import _run_native
from apme_engine.graph.types import ViolationDict
from apme_engine.molecule import validate_molecule

CONFIG = "molecule/default/molecule.yml"
PLAYBOOK = b"- hosts: all\n  tasks: []\n"


def _aliased_invalid_plays(count: int, text: str, *, noqa: bool = False) -> bytes:
    """Create repeated diagnostic paths sharing one full source location.

    Args:
        count: Number of plays referencing the same anchored mapping.
        text: Literal scalar content of an invalid tasks section.
        noqa: Whether the diagnostic line includes an inline suppression.

    Returns:
        Unexpanded playbook bytes containing one source excerpt.
    """
    marker = " # noqa: L119" if noqa else ""
    return (f"- &bad\n  hosts: all\n  tasks: |{marker}\n    {text}\n" + "- *bad\n" * (count - 1)).encode()


def _scan(source: str, extra: dict[str, bytes] | None = None) -> list[ViolationDict]:
    """Assess one scenario with an optional snapshot.

    Args:
        source: Scenario config source.
        extra: Other supplied files.

    Returns:
        Native Molecule findings.
    """
    return validate_molecule({CONFIG: source.encode(), **(extra or {})})


def test_native_migrated_args_retain_source_for_schema_error() -> None:
    """Errors after migration point to supplied legacy settings rather than defaults."""
    findings = _scan("shared_state: true\nprovisioner:\n  ansible_args: wrong-type\n")
    schema = [item for item in findings if item["rule_id"] == "L115"]
    assert len(schema) == 1
    assert schema[0]["path"] == "$.provisioner.ansible_args"
    assert schema[0]["line"] == 3


@pytest.mark.parametrize(  # type: ignore[untyped-decorator]
    "source",
    [
        "ansible: []\nprovisioner:\n  playbooks:\n    converge: missing.yml\n",
        "ansible:\n  executor: []\nprovisioner:\n  ansible_args: []\n",
        "ansible:\n  executor:\n    args: []\nprovisioner:\n  ansible_args: []\n",
        "ansible: {}\nprovisioner: []\n",
    ],
)
def test_native_invalid_migration_parents_do_not_abort_validation(source: str) -> None:
    """Malformed mixed configuration remains a schema diagnostic.

    Args:
        source: Native/legacy combination with a malformed parent node.
    """
    assert any(item["rule_id"] == "L115" for item in _scan(source))


def test_native_sequences_and_playbook_arguments_receive_checks() -> None:
    """Native scenarios retain action checks and support repeated verify stages."""
    source = "ansible: {}\nscenario:\n  test_sequence:\n    - verify check.yml\n    - verify check.yml\n"
    assert _scan(source, {"molecule/default/check.yml": PLAYBOOK}) == []
    assert any(item["rule_id"] == "L116" for item in _scan(source))
    assert any(item["rule_id"] == "L117" for item in _scan(source.replace("verify check.yml", "veriffy")))


def test_native_and_legacy_scenarios_are_independent() -> None:
    """Mixed repositories can contain both families in one uploaded snapshot."""
    assert (
        _scan(
            "provisioner:\n  playbooks:\n    converge: converge.yml\n",
            {
                "molecule/default/converge.yml": PLAYBOOK,
                "molecule/native/molecule.yml": b"ansible:\n  playbooks:\n    converge: converge.yml\n",
                "molecule/native/converge.yml": PLAYBOOK,
            },
        )
        == []
    )


def test_bundled_molecule_profiles_have_verified_provenance() -> None:
    """Both offline schemas are immutable snapshots with matching hashes."""
    import hashlib
    import json

    from apme_engine import molecule

    assets = Path(molecule.__file__).parent / "data"
    manifest = json.loads((assets / "provenance.json").read_text())
    assert manifest["minimum_version"] == "24.9.0"
    assert {profile["version"] for profile in manifest["profiles"]} == {"24.9.0", "26.11.0"}
    for profile in manifest["profiles"]:
        assert len(profile["commit"]) == 40
        blob = (assets / f"molecule-{profile['version']}.json").read_bytes()
        assert hashlib.sha256(blob).hexdigest() == profile["schema_sha256"]
        assert profile["commit"] in profile["schema_url"]
        driver_blob = (assets / f"driver-{profile['version']}.json").read_bytes()
        assert hashlib.sha256(driver_blob).hexdigest() == profile["driver_schema_sha256"]
        assert profile["commit"] in profile["driver_schema_url"]


def test_source_identity_and_inline_suppression_remain_local() -> None:
    """Independent missing references retain distinct full-mode suppressions."""
    from apme.v1.engine_pb2 import RuleConfig
    from apme_engine.daemon.engine_scan import _apply_rule_configs, _filter_file_noqa
    from apme_engine.fingerprint import compute_fingerprint

    findings = _scan("provisioner:\n  playbooks:\n    converge: missing.yml  # noqa: L116\n    prepare: other.yml\n")
    assert len(findings) == 2
    fingerprints = {compute_fingerprint(str(item["rule_id"]), str(item["original_yaml"])) for item in findings}
    assert len(fingerprints) == 2
    kept = _filter_file_noqa(findings)
    assert len(kept) == 1
    assert kept[0]["line"] == 4
    assert (
        len(_filter_file_noqa(_apply_rule_configs(findings, [RuleConfig(rule_id="L116", enabled=True, enforced=True)])))
        == 2
    )


def test_yaml_merge_preserves_explicit_reference_origins() -> None:
    """An anchored missing reference retains its original source and line."""
    findings = _scan("provisioner:\n  env: &playbooks\n    converge: missing.yml\n  playbooks:\n    <<: *playbooks\n")
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "L116"
    assert findings[0]["line"] == 3


def test_l119_accepts_yaml_merged_play_keys() -> None:
    """A hosts key provided through a safe YAML merge is a valid play."""
    assert not _scan(
        "provisioner:\n  playbooks:\n    converge: converge.yml\n",
        {
            "molecule/default/converge.yml": b"- <<: {hosts: all}\n  tasks: []\n",
        },
    )


def test_interpolation_precedes_flow_sequence_parsing() -> None:
    """Molecule placeholders can become valid YAML only after substitution."""
    assert not _scan("provisioner:\n  ansible_args: [${ARG}]\n", {".env.yml": b"ARG: --check\n"})


def test_unresolved_flow_sequence_needs_context() -> None:
    """Unexpanded flow placeholders cannot prove that config YAML is invalid."""
    findings = _scan("provisioner:\n  ansible_args: [${ARG}]\n")
    assert {item["rule_id"] for item in findings} == {"L118"}


def test_legacy_stage_mapping_is_not_a_path() -> None:
    """Only driver override sections may map stage names to references."""
    findings = _scan("provisioner:\n  playbooks:\n    converge: {}\n")
    assert any(item["rule_id"] == "L116" for item in findings)


@pytest.mark.parametrize(  # type: ignore[untyped-decorator]
    "source",
    [
        "driver:\n  options:\n    managed: wrong\n",
        "platforms:\n  - groups: [test]\n",
    ],
)
def test_default_driver_schema_is_assessed(source: str) -> None:
    """The built-in driver contract supplements the permissive core schema.

    Args:
        source: Invalid default-driver fragment.
    """
    assert any(item["rule_id"] == "L115" for item in _scan(source))


def test_unknown_conditional_selector_does_not_prove_branch_invalid() -> None:
    """An unresolved dependency type cannot select a definitive schema branch."""
    findings = _scan("dependency:\n  name: ${DEPENDENCY}\n")
    assert {item["rule_id"] for item in findings} == {"L118"}


@pytest.mark.parametrize("section", ["provisioner", "ansible"])  # type: ignore[untyped-decorator]
def test_misspelled_playbook_stage_is_not_silently_accepted(section: str) -> None:
    """A present file does not make an unused stage name valid.

    Args:
        section: Legacy or native configuration family.
    """
    findings = _scan(
        f"{section}:\n  playbooks:\n    convergge: converge.yml\n", {"molecule/default/converge.yml": PLAYBOOK}
    )
    assert any(item["rule_id"] == "L115" for item in findings)


@pytest.mark.parametrize("section", ["provisioner", "ansible"])  # type: ignore[untyped-decorator]
def test_unknown_playbook_stage_needs_context(section: str) -> None:
    """An unresolved key cannot prove a playbook stage is invalid.

    Args:
        section: Legacy or native configuration family.
    """
    findings = _scan(f'{section}:\n  playbooks:\n    "${{STAGE}}": converge.yml\n')
    assert {item["rule_id"] for item in findings} == {"L118"}


def test_ignored_lifecycle_arguments_have_a_semantic_warning() -> None:
    """Unused converge arguments are diagnosed without treating them as files."""
    findings = _scan('scenario:\n  test_sequence: ["converge ignored.yml"]\n')
    assert {item["rule_id"] for item in findings} == {"L117"}
    assert "ignored" in str(findings[0]["message"])


def test_scenario_name_uses_merged_override() -> None:
    """Explicit and inherited scenario names resolve before the second load."""
    for shared in (False, True):
        name = "scenario:\n  name: renamed\n"
        source = "provisioner:\n  playbooks:\n    converge: ${MOLECULE_SCENARIO_NAME}.yml\n"
        extra = {"molecule/default/renamed.yml": PLAYBOOK}
        if shared:
            extra[".config/molecule/config.yml"] = name.encode()
        else:
            source += name
        assert not _scan(source, extra)


def test_native_collection_scenario_name_includes_nested_path() -> None:
    """Native collection names are relative to extensions/molecule."""
    root = "extensions/molecule/group/default/"
    assert not validate_molecule(
        {
            root + "molecule.yml": b"ansible:\n  playbooks:\n    converge: ${MOLECULE_SCENARIO_NAME}.yml\n",
            root + "group/default.yml": PLAYBOOK,
        }
    )


def test_repeated_action_playbooks_are_parsed_once() -> None:
    """Repeated valid verification steps do not repeat structural parsing."""
    from apme_engine.molecule import analysis

    with patch.object(analysis, "_playbook", wraps=analysis._playbook) as assess:
        assert not _scan(
            'scenario:\n  test_sequence: ["verify check.yml", "verify check.yml"]\n',
            {
                "molecule/default/check.yml": PLAYBOOK,
            },
        )
    assert assess.call_count == 1


def test_dynamic_import_context_is_never_evaluated() -> None:
    """Unknown import expressions produce a coverage notice without execution."""
    with patch("subprocess.run", side_effect=AssertionError("No expressions may execute")):
        findings = _scan(
            "",
            {"molecule/default/converge.yml": b"- import_playbook: \"{{ lookup('pipe', 'unexpected-command') }}\"\n"},
        )
    assert {item["rule_id"] for item in findings} == {"L118"}


async def test_fix_session_passes_non_yaml_reference_targets() -> None:
    """The real session scan closure retains uploaded INI inventory content."""
    from collections.abc import AsyncIterator, Awaitable, Callable
    from types import SimpleNamespace
    from typing import cast

    from apme.v1.engine_pb2 import SessionEvent
    from apme_engine.daemon.engine_server import EngineServicer
    from apme_engine.daemon.session import SessionState

    session = SessionState(session_id="molecule-full-snapshot")
    session.working_files = {
        CONFIG: b"provisioner:\n  inventory:\n    links:\n      hosts: inventory.ini\n",
        "molecule/default/inventory.ini": b"[all]\ninstance\n",
    }
    session.original_files = dict(session.working_files)
    seen: list[str] = []

    async def pipeline(
        _self: EngineServicer, root: Path, files: list[common_pb2.File], scan_id: str, **options: object
    ) -> tuple[object, ...]:
        """Exercise Native against precisely the files dispatched by the session.

        Args:
            _self: Patched servicer instance.
            root: Materialized project root.
            files: Actual dispatched snapshot.
            scan_id: Scan correlation ID.
            **options: Scan options passed by the session.

        Returns:
            Empty pipeline metadata with real Native file findings.
        """
        seen.extend(file.path for file in files)
        findings = _run_native(validate_pb2.ValidateRequest(files=files)).violations
        return findings, None, None, [], {}, None, [], set(), set(), None

    async def assess(_self: EngineServicer, **options: object) -> AsyncIterator[SessionEvent]:
        """Invoke the real scan closure without graph remediation machinery.

        Args:
            _self: Patched servicer instance.
            **options: Session assessment inputs, including the scan callback.

        Yields:
            SessionEvent: Marker after successful snapshot assessment.
        """
        scan = cast(Callable[[list[str]], Awaitable[list[ViolationDict]]], options["scan_fn"])
        assert await scan(cast(list[str], options["yaml_paths"])) == []
        yield SessionEvent()

    servicer = EngineServicer()
    try:
        with (
            patch.object(EngineServicer, "_format_files", return_value=SimpleNamespace(diffs=[], skipped=[])),
            patch.object(EngineServicer, "_scan_pipeline", pipeline),
            patch.object(EngineServicer, "_session_graph_remediate", assess),
        ):
            _ = [event async for event in servicer._session_process(session, "molecule-full-snapshot")]
    finally:
        session.cleanup()
    assert set(seen) == set(session.working_files)


def test_complex_yaml_keys_cannot_hide_alias_cycles() -> None:
    """Complex-key values cannot bypass structural limits or lose other findings."""
    findings = _scan(
        "provisioner:\n  env:\n    ? [a, b]\n    : &cycle [*cycle]\n",
        {
            "molecule/other/molecule.yml": b"scenario:\n  test_sequence: [invalid]\n",
        },
    )
    assert {item["rule_id"] for item in findings} == {"L115", "L117"}


def test_literal_playbook_imports_are_checked_recursively() -> None:
    """Local import targets receive static structure and missing-file checks."""
    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": b"- import_playbook: ../shared/site.yml\n",
            "molecule/shared/site.yml": b"- import_playbook: missing.yml\n",
        },
    )
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "L116"
    assert findings[0]["file"] == "molecule/shared/site.yml"


def test_playbook_import_cycles_terminate_statically() -> None:
    """Recursive imports produce a diagnostic without execution or recursion failure."""
    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": b"- import_playbook: ../shared/site.yml\n",
            "molecule/shared/site.yml": b"- import_playbook: ../default/converge.yml\n",
        },
    )
    assert any(item["rule_id"] == "L119" for item in findings)


def test_yaml_merged_imports_are_checked_statically() -> None:
    """Imports inherited through YAML merge keys cannot bypass traversal."""
    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": b"- <<: {import_playbook: ../../site.yml}\n",
            "site.yml": b"- import_playbook: missing.yml\n",
        },
    )
    assert any(item["rule_id"] == "L116" and item["file"] == "site.yml" for item in findings)


def test_projects_without_molecule_are_unchanged() -> None:
    """Both public helpers accept ordinary projects without scenario files."""
    from apme_engine.molecule import molecule_playbook_paths

    files = {"site.yml": PLAYBOOK}
    assert validate_molecule(files) == []
    assert molecule_playbook_paths(files) == frozenset()


def test_recursive_yaml_findings_support_full_fingerprints() -> None:
    """Rejected alias cycles cannot crash downstream content suppression."""
    from apme_engine.fingerprint import compute_fingerprint

    findings = _scan("x: &cycle [*cycle]\n")
    assert findings[0]["rule_id"] == "L115"
    assert compute_fingerprint("L115", str(findings[0]["original_yaml"]))


@pytest.mark.parametrize("action", ["create", "destroy", "prepare"])  # type: ignore[untyped-decorator]
def test_collection_import_without_uploaded_collection_is_context(action: str) -> None:
    """Collection imports need collection context rather than a local file.

    Args:
        action: Collection playbook named in the reported deployed output.
    """
    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": (
                f"- ansible.builtin.import_playbook: david_igou.molecule_provisioners.{action}\n".encode()
            )
        },
    )
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "L118"
    assert "collection" in str(findings[0]["message"]).lower()


@pytest.mark.parametrize("reference", ["example.testing.create", "example.testing.nested.create.yaml"])  # type: ignore[untyped-decorator]
def test_uploaded_collection_import_is_assessed(reference: str) -> None:
    """Available collection playbooks get the same structural checks as local files.

    Args:
        reference: FQCN with or without subdirectories and an extension.
    """
    target = "collections/ansible_collections/example/testing/playbooks/"
    target += "nested/create.yaml" if reference.endswith(".yaml") else "create.yml"
    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": f"- import_playbook: {reference}\n".encode(),
            target: b"settings: not-a-playbook\n",
        },
    )
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "L119"
    assert findings[0]["file"] == target


def test_collection_project_import_uses_supplied_metadata() -> None:
    """A source collection can refer to its own playbooks through its FQCN."""
    assert not _scan(
        "",
        {
            "galaxy.yml": b"namespace: example\nname: testing\n",
            "molecule/default/converge.yml": b"- import_playbook: example.testing.create\n",
            "playbooks/create.yml": PLAYBOOK,
        },
    )


@pytest.mark.parametrize("section", ["ansible", "provisioner"])  # type: ignore[untyped-decorator]
def test_molecule_generated_inventory_argument_is_valid(section: str) -> None:
    """Molecule provides ephemeral paths; argument use does not need their contents.

    Args:
        section: Native or legacy argument layout.
    """
    arguments = "['--inventory=${MOLECULE_EPHEMERAL_DIRECTORY}/inventory/']"
    source = (
        f"ansible:\n  executor:\n    args:\n      ansible_playbook: {arguments}\n"
        if section == "ansible"
        else f"provisioner:\n  ansible_args: {arguments}\n"
    )
    assert not _scan(source)


def test_generated_playbook_reference_still_needs_context() -> None:
    """A symbolic generated path must never turn into a missing local file."""
    findings = _scan("ansible:\n  playbooks:\n    converge: ${MOLECULE_EPHEMERAL_DIRECTORY}/generated.yml\n")
    assert {item["rule_id"] for item in findings} == {"L118"}


def test_shared_optional_reference_identifies_each_affected_scenario() -> None:
    """Shared file origins must not collapse distinct scenario-relative absences."""
    findings = _scan(
        "",
        {
            ".config/molecule/config.yml": b"ansible:\n  playbooks:\n    side_effect: side_effect.yml\n",
            "molecule/other/molecule.yml": b"",
            "molecule/present/molecule.yml": b"",
            "molecule/present/side_effect.yml": PLAYBOOK,
        },
    )
    assert len(findings) == 2
    assert all(item["rule_id"] == "L116" for item in findings)
    assert all(item["file"] == ".config/molecule/config.yml" and item["line"] == 3 for item in findings)
    assert all("optional" in str(item["message"]) and "skip" in str(item["message"]) for item in findings)
    assert any("molecule/default/molecule.yml" in str(item["message"]) for item in findings)
    assert any("molecule/other/molecule.yml" in str(item["message"]) for item in findings)
    assert not any("molecule/present/molecule.yml" in str(item["message"]) for item in findings)


@pytest.mark.parametrize("extension", ["", ".yml", ".yaml"])  # type: ignore[untyped-decorator]
def test_collection_import_supports_uploaded_install_layout(extension: str) -> None:
    """Qualified targets preserve Ansible's extension lookup conventions.

    Args:
        extension: Explicit import extension, if supplied.
    """
    assert not _scan(
        "",
        {
            "molecule/default/converge.yml": f"- import_playbook: example.testing.prepare{extension}\n".encode(),
            "ansible_collections/example/testing/playbooks/prepare" + (extension or ".yaml"): PLAYBOOK,
        },
    )


def test_dotted_local_playbook_is_not_assumed_to_be_a_collection() -> None:
    """Explicit local dotted paths still get missing-file checks."""
    findings = _scan("", {"molecule/default/converge.yml": b"- import_playbook: ./example.testing.prepare.yml\n"})
    assert {item["rule_id"] for item in findings} == {"L116"}
    assert not _scan(
        "",
        {
            "molecule/default/converge.yml": b"- import_playbook: example.testing.prepare.yml\n",
            "molecule/default/example.testing.prepare.yml": PLAYBOOK,
        },
    )


def test_unrelated_collection_metadata_cannot_satisfy_an_import() -> None:
    """Uploaded playbooks are not assigned to a collection with a different name."""
    findings = _scan(
        "",
        {
            "galaxy.yml": b"namespace: unrelated\nname: collection\n",
            "molecule/default/converge.yml": b"- import_playbook: example.testing.prepare\n",
            "playbooks/prepare.yml": PLAYBOOK,
        },
    )
    assert {item["rule_id"] for item in findings} == {"L118"}


def test_collection_playbook_imports_keep_missing_local_targets() -> None:
    """Resolving an uploaded collection does not skip its ordinary local imports."""
    target = "collections/ansible_collections/example/testing/playbooks/prepare.yml"
    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": b"- import_playbook: example.testing.prepare\n",
            target: b"- import_playbook: missing.yml\n",
        },
    )
    assert len(findings) == 1
    assert findings[0]["rule_id"] == "L116"
    assert findings[0]["file"] == target


def test_runtime_path_recognition_preserves_unknown_variables_and_host_isolation() -> None:
    """Only documented generated variables are recognized, without host lookup."""
    source = (
        "ansible:\n  executor:\n    args:\n      ansible_playbook:\n"
        "        - --inventory=${MOLECULE_EPHEMERAL_DIRECTORY}/${EXTERNAL}\n"
    )
    with patch.dict("os.environ", {"EXTERNAL": "host-secret", "MOLECULE_EPHEMERAL_DIRECTORY": "host-private"}):
        findings = _scan(source)
    assert {item["rule_id"] for item in findings} == {"L118"}
    assert "host-secret" not in str(findings)
    assert "host-private" not in str(findings)


@pytest.mark.parametrize(
    "variable", ["MOLECULE_FILE", "MOLECULE_STATE_FILE", "MOLECULE_INSTANCE_CONFIG", "MOLECULE_INVENTORY_FILE"]
)  # type: ignore[untyped-decorator]
def test_generated_file_paths_remain_unavailable_references(variable: str) -> None:
    """Generated files cannot be claimed present merely by recognizing their names.

    Args:
        variable: Documented Molecule-generated runtime file variable.
    """
    findings = _scan(f"ansible:\n  playbooks:\n    converge: ${{{variable}}}\n")
    assert {item["rule_id"] for item in findings} == {"L118"}


def test_noqa_on_child_data_does_not_suppress_an_unrelated_import() -> None:
    """Only the diagnostic line controls inline suppression, not its child data."""
    from apme_engine.daemon.engine_scan import _filter_file_noqa

    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": (
                b"- import_playbook: first-missing.yml\n  vars:\n    note: value # noqa: L116\n"
                b"- import_playbook: second-missing.yml # noqa: L116\n"
            )
        },
    )
    assert len(findings) == 2
    kept = _filter_file_noqa(findings)
    assert len(kept) == 1
    assert kept[0]["line"] == 1
    assert "note:" in str(kept[0]["original_yaml"])


def test_l115_uses_the_profile_message_for_rejected_values() -> None:
    """Report the accepted set from the bundled profile instead of a keyword."""
    findings = _scan("driver:\n  name: ansible\n")
    assert [item["rule_id"] for item in findings] == ["L115"]
    message = str(findings[0]["message"])
    assert "24.9.0 schema: is not one of [" in message
    assert "anyOf" not in message


def test_l118_external_driver_notice_is_advisory() -> None:
    """A supported external driver needs a coverage notice, not a warning."""
    findings = _scan("driver:\n  name: docker\n")
    assert [(item["rule_id"], item["severity"]) for item in findings] == [("L118", "info")]


def test_l118_non_ansible_verifier_notice_is_advisory() -> None:
    """Verifier code outside Ansible playbooks is reported without gating CI."""
    findings = _scan("verifier:\n  name: testinfra\n")
    assert [item["severity"] for item in findings if item["rule_id"] == "L118"] == ["info"]


def test_escaped_dollar_suppresses_variable_context_notice() -> None:
    """`$$` stays an escaped literal, so it cannot be an unresolved reference."""
    findings = _scan("driver:\n  name: $$literal\n")
    assert [item["rule_id"] for item in findings] == ["L115"]


def test_equivalent_snapshot_spellings_resolve_shared_configuration() -> None:
    """`./`, doubled, and trailing-separator spellings address the same file."""
    findings = validate_molecule(
        {
            "./molecule/default/molecule.yml": b"driver:\n  name: default\n",
            "./.config//molecule/config.yml": b"verifier:\n  name: bogus\n",
        }
    )
    assert [(item["rule_id"], item["file"], item["line"]) for item in findings if item["rule_id"] == "L115"] == [
        ("L115", ".config/molecule/config.yml", 2)
    ]


@pytest.mark.parametrize(  # type: ignore[untyped-decorator]
    ("path", "expected"),
    [
        ("$", True),
        ("$.driver.name", True),
        ("$[0].tasks", True),
        ("", False),
        ("3f1c9b7e-node-id", False),
        ("$x", False),
    ],
)
def test_file_finding_detection_matches_yaml_path_shape(path: str, expected: bool) -> None:
    """Only source positions are treated as file findings, not node identifiers.

    Args:
        path: Finding path field.
        expected: Whether the finding is a file diagnostic.
    """
    from apme_engine.daemon.engine_scan import _is_file_finding

    assert _is_file_finding({"path": path}) is expected


def test_wide_config_merge_does_not_rescan_all_origins_per_key() -> None:
    """Wide config layers have a bounded number of full source-map traversals."""
    from typing import cast
    from unittest.mock import MagicMock

    from apme_engine.molecule import analysis

    layer = analysis._load("config.yml", "".join(f"key_{index}: {index}\n" for index in range(2000)).encode(), {})
    origins = MagicMock(wraps=layer.origins)
    layer.origins = cast(dict[analysis.YamlPath, analysis._Location], origins)
    target = analysis._Document()
    analysis._merge(target, layer)
    assert len(target.data) == 2000
    assert len(target.origins) == 2000
    assert origins.items.call_count <= 4


async def test_native_rpc_reported_multi_scenario_pattern() -> None:
    """The deployed output pattern retains real coverage limits without false paths."""
    from apme_engine.daemon.native_validator_server import NativeValidatorServicer

    names = [
        "armbian-netboot",
        "codex-desktop",
        "default",
        "devenv",
        "ghapp",
        "grafana-kiosk",
        "kubernetes-k3s",
        "kubernetes-kubeadm",
        "kubernetes-vps",
        "linux-maintenance",
        "upsmonitor",
        "windows-domain",
        "windows-general",
        "windows-image-build",
    ]
    arguments = (
        "  executor:\n    args:\n      ansible_playbook:\n"
        "        - --inventory=${MOLECULE_EPHEMERAL_DIRECTORY}/inventory/\n"
    )
    files = {
        ".config/molecule/config.yml": (
            "ansible:\n"
            + arguments
            + "  playbooks:\n    create: ../shared/create.yml\n    destroy: ../shared/destroy.yml\n"
            "    prepare: ../shared/prepare.yml\n    side_effect: side_effect.yml\n"
        ).encode()
    }
    for name in names:
        files[f"molecule/{name}/molecule.yml"] = b""
        if name != "armbian-netboot":
            files[f"molecule/{name}/side_effect.yml"] = PLAYBOOK
    files["molecule/armbian-netboot/molecule.yml"] = (
        "ansible:\n"
        + arguments
        + "  playbooks:\n    create: create.yml\n    destroy: destroy.yml\n    prepare: prepare.yml\n"
    ).encode()
    for directory in ("shared", "armbian-netboot"):
        for action in ("create", "destroy", "prepare"):
            files[f"molecule/{directory}/{action}.yml"] = (
                f"- ansible.builtin.import_playbook: david_igou.molecule_provisioners.{action}\n".encode()
            )
    request = validate_pb2.ValidateRequest(
        files=[common_pb2.File(path=path, content=content) for path, content in files.items()]
    )
    with patch("subprocess.run", side_effect=AssertionError("Static checks cannot execute project code")):
        response = await NativeValidatorServicer().Validate(request, None)  # type: ignore[arg-type]
    findings = response.violations  # type: ignore[attr-defined]
    assert sum(finding.rule_id == "L116" for finding in findings) == 1
    assert sum(finding.rule_id == "L118" for finding in findings) == 6
    assert len(findings) == 7
    missing = next(finding for finding in findings if finding.rule_id == "L116")
    assert "molecule/armbian-netboot/molecule.yml" in missing.message
    assert "optional" in missing.message
    assert all("Collection" in finding.message for finding in findings if finding.rule_id == "L118")
    assert response.diagnostics.files_received == len(files)  # type: ignore[attr-defined]


@pytest.mark.parametrize("metadata", [b"namespace: example\nname: testing\n", b"namespace: [\n"])  # type: ignore[untyped-decorator]
def test_collection_metadata_is_parsed_once_per_request(metadata: bytes) -> None:
    """Repeated imports cache both valid and malformed project metadata.

    Args:
        metadata: Valid or malformed uploaded collection metadata.
    """
    from apme_engine.molecule import analysis

    source = "- import_playbook: example.testing.prepare\n" * 25
    with patch.object(analysis, "_load", wraps=analysis._load) as load:
        _scan(
            "",
            {
                "molecule/default/converge.yml": source.encode(),
                "galaxy.yml": metadata,
                "playbooks/prepare.yml": PLAYBOOK,
            },
        )
    assert sum(call.args[0] == "galaxy.yml" for call in load.call_args_list) == 1


def test_first_collection_copy_cannot_be_bypassed_to_find_a_playbook() -> None:
    """A later collection copy must not hide missing content in the first one."""
    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": b"- import_playbook: example.testing.prepare\n",
            "collections/ansible_collections/example/testing/README.md": b"First installed copy",
            "ansible_collections/example/testing/playbooks/prepare.yml": PLAYBOOK,
        },
    )
    assert {item["rule_id"] for item in findings} == {"L118"}


@pytest.mark.parametrize("reference", ["123.testing.prepare", "class.testing.prepare", "example.class.prepare"])  # type: ignore[untyped-decorator]
def test_invalid_collection_identifiers_are_not_resolved_as_collections(reference: str) -> None:
    """Python-invalid collection names must retain local missing-reference checks.

    Args:
        reference: Identifier rejected by Ansible's collection loader.
    """
    namespace, collection, _ = reference.split(".")
    findings = _scan(
        "",
        {
            "molecule/default/converge.yml": f"- import_playbook: {reference}\n".encode(),
            f"ansible_collections/{namespace}/{collection}/playbooks/prepare.yml": PLAYBOOK,
        },
    )
    assert {item["rule_id"] for item in findings} == {"L116"}


def test_nested_collection_scenario_can_resolve_sibling_collection() -> None:
    """Scenarios in an installed source collection can inspect uploaded siblings."""
    root = "ansible_collections/example/testing/"
    assert not validate_molecule(
        {
            root + "extensions/molecule/default/molecule.yml": b"",
            root + "extensions/molecule/default/converge.yml": b"- import_playbook: other.tools.prepare\n",
            "ansible_collections/other/tools/playbooks/prepare.yml": PLAYBOOK,
        }
    )


def test_validators_share_neutral_molecule_analysis_without_importing_each_other() -> None:
    """L057 reuses the neutral assessment instead of the Native validator module.

    Ansible ``L057`` must exclude statically assessed scenario playbooks, and the
    Native validator must run L115-L119. Both read the same shared analysis, so
    that analysis lives in ``apme_engine.molecule`` and validator packages stay
    independent of one another (ADR-076).
    """
    import ast

    from apme_engine.molecule import molecule_playbook_paths

    validators_dir = Path(__file__).resolve().parent.parent / "src" / "apme_engine" / "validators"
    sibling_packages = {entry.name for entry in validators_dir.iterdir() if entry.is_dir()}
    sibling_packages = {name for name in sibling_packages if not name.startswith("_")}
    offenders: list[str] = []
    for module in sorted(validators_dir.rglob("*.py")):
        package = module.relative_to(validators_dir).parts[0]
        imported: list[str] = []
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module and not node.level:
                imported.append(node.module)
            elif isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
        for name in imported:
            parts = name.split(".")
            if parts[:2] != ["apme_engine", "validators"] or len(parts) < 3:
                continue
            if parts[2] in sibling_packages - {package}:
                offenders.append(f"{module.relative_to(validators_dir)} imports {name}")
    assert offenders == []

    assert molecule_playbook_paths({"molecule/default/molecule.yml": b""}) == frozenset()


def test_shared_scenario_fragment_is_not_assessed_in_its_own_directory() -> None:
    """A shared fragment is only meaningful once a scenario layers it in.

    Molecule discovers ``molecule/*/molecule.yml`` for roles and
    ``extensions/molecule/**/molecule.yml`` for collections. Collection role
    tests commonly keep one shared configuration one directory deeper, where its
    scenario-relative references would all appear absent.
    """
    from apme_engine.molecule import molecule_playbook_closure

    fragment = {
        "molecule/zabbix_agent_tests/common/molecule.yml": (
            b"provisioner:\n  playbooks:\n    converge: converge.yml\n"
        ),
    }
    assert validate_molecule(fragment) == []
    assert molecule_playbook_closure(fragment) == (frozenset(), False)


def test_collection_nested_scenario_configuration_is_still_assessed() -> None:
    """Nested collection scenarios keep their checks."""
    findings = validate_molecule(
        {
            "extensions/molecule/group/agent/molecule.yml": b"provisioner:\n  playbooks:\n    converge: missing.yml\n",
        }
    )
    assert [finding["rule_id"] for finding in findings] == ["L116"]
    assert findings[0]["file"] == "extensions/molecule/group/agent/molecule.yml"


def test_jinja_comment_marker_needs_template_context() -> None:
    """A ``{# ... #}`` comment in a path is a template, not a literal filename."""
    findings = _scan(
        "provisioner:\n  playbooks:\n    converge: '{# note #}converge.yml'\n",
        {"molecule/default/converge.yml": PLAYBOOK},
    )
    assert [finding["rule_id"] for finding in findings] == ["L118"]
    assert findings[0]["severity"] == "medium"


def test_environment_fallback_resolves_a_supplied_default() -> None:
    """``${VAR:-$OTHER}`` follows Molecule's recursive fallback resolution."""
    assert (
        _scan(
            "provisioner:\n  playbooks:\n    converge: ${PLAYBOOK:-$OTHER}.yml\n",
            {".env.yml": b"OTHER: converge\n", "molecule/default/converge.yml": PLAYBOOK},
        )
        == []
    )


def test_unattached_notice_survives_approval_reconciliation() -> None:
    """A finding without a source position or graph node is retained verbatim.

    Skipped-check notices describe the run rather than a file or node, so no
    rescan or ledger query can reproduce them.
    """
    from apme.v1.engine_pb2 import FixReport
    from apme_engine.daemon.session import SessionState
    from apme_engine.daemon.session_approval import _reconcile_after_approval
    from apme_engine.graph.content_graph import ContentGraph

    notice: ViolationDict = {
        "rule_id": "L057",
        "severity": "info",
        "message": "Molecule runtime exclusions were limited to identified content",
        "file": "",
        "line": 1,
        "path": "",
        "scope": "playbook",
    }
    session = SessionState(session_id="molecule-unattached")
    session.unattached_violations = [dict(notice)]
    session.report = FixReport(passes=1)
    _reconcile_after_approval(session, ContentGraph(), set())
    assert [item["message"] for item in session.remaining_manual] == [notice["message"]]
    assert session.report.remaining_manual == 1
    session.reset_partial_run_state()
    assert session.unattached_violations == []


def test_unresolved_value_does_not_hide_unsupported_key() -> None:
    """A key with unknown context is still reported as unsupported.

    The key name is known statically, so an unresolved value only suppresses
    checks that depend on that value.
    """
    findings = _scan("bogus: ${UNSET_VALUE}\n")
    assert [finding["rule_id"] for finding in findings] == ["L115", "L118"]
    for finding in findings:
        assert finding["path"] == "$.bogus"
    assert "not supported" in str(findings[0]["message"])


def test_unresolved_key_name_is_not_reported_as_unsupported() -> None:
    """A template in the key position cannot be judged against the schema."""
    assert [finding["rule_id"] for finding in _scan("${KEY_NAME}: 1\n")] == ["L118"]


def test_expanded_duplicate_key_reports_the_source_line() -> None:
    """Substituted newlines must not move a diagnostic off the source line.

    The reported line has to name the duplicate key as written in the upload,
    because that is the line a suppression comment or an editor jump uses.
    """
    findings = _scan(
        "driver:\n  name: ${TOKEN}\n  name: delegated\n",
        {".env.yml": b"TOKEN: |\n  good\n  extra\n"},
    )
    assert [(finding["rule_id"], finding["line"]) for finding in findings] == [("L115", 3)]
    assert findings[0]["original_yaml"] == "  name: delegated"


def test_expansion_limit_counts_encoded_bytes() -> None:
    """A multi-byte substitution is charged in bytes, like the source limit."""
    value = "\U0001f600" * 1_048_500
    findings = _scan(
        "driver:\n  options:\n    image: ${TOKEN}${TOKEN}\n",
        {".env.yml": f'TOKEN: "{value}"\n'.encode()},
    )
    assert [finding["rule_id"] for finding in findings] == ["L115"]
    assert findings[0]["severity"] == "medium"


def test_molecule_yaml_scenario_notes_molecule_yml_discovery() -> None:
    """Molecule only discovers ``molecule.yml``, so a ``.yaml`` file is flagged.

    The configuration is still assessed; the notice explains why the scenario
    would never run.
    """
    findings = validate_molecule({"molecule/default/molecule.yaml": b"driver:\n  name: default\n"})
    assert [(finding["rule_id"], finding["severity"], finding["line"]) for finding in findings] == [("L118", "info", 1)]
    assert "molecule.yml" in str(findings[0]["message"])
    assert validate_molecule({"molecule/default/molecule.yml": b"driver:\n  name: default\n"}) == []


def test_snapshot_paths_outside_the_project_are_ignored() -> None:
    """Absolute and parent-relative keys never become diagnostic locations."""
    source = b"driver:\n  name: ${UNSET_VALUE}\n"
    for path in (
        "/etc/molecule/default/molecule.yml",
        "../outside/molecule/default/molecule.yml",
        "shared/../../molecule/default/molecule.yml",
        "molecule/default/mol\x00ecule.yml",
    ):
        assert validate_molecule({path: source}) == []
    inside = validate_molecule({"shared/molecule/default/molecule.yml": source})
    assert [finding["file"] for finding in inside] == ["shared/molecule/default/molecule.yml"]
