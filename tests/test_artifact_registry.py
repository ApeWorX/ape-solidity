from unittest import mock

import pytest
from ape import Project
from ape.exceptions import CompilerError
from packaging.version import Version
from solcx.exceptions import SolcInstallationError

from ape_solidity._utils import get_pragma_spec_from_str
from ape_solidity.exceptions import SolcInstallError

MIRROR_URL = "https://artifacts.example/solc-mirror"
EXACT_VERSION = Version("0.8.28")
COMMIT_VERSION = Version("0.8.28+commit.deadbeef")


def create_solidity_project(tmp_path, sources, config_yaml="name: SolidityProject\n"):
    project_path = tmp_path / "SolidityProject"
    contracts_path = project_path / "contracts"
    contracts_path.mkdir(parents=True)
    (project_path / "ape-config.yaml").write_text(config_yaml, encoding="utf8")
    for name, source in sources.items():
        (contracts_path / name).write_text(source, encoding="utf8")

    return Project(project_path)


def _clear_compiler_caches(compiler):
    compiler.__dict__.pop("available_versions", None)
    compiler.__dict__.pop("_local_listing_failed", None)
    compiler.__dict__.pop("_project_listing_failed", None)
    compiler.__dict__.pop("_project_available_versions", None)


@pytest.fixture(autouse=True)
def clear_available_versions_cache(compiler):
    _clear_compiler_caches(compiler)
    yield
    _clear_compiler_caches(compiler)


@pytest.fixture
def mock_add_commit_hash(mocker):
    def _add_commit_hash(version):
        base = Version(str(version).split("+", maxsplit=1)[0])
        return Version(f"{base.base_version}+commit.deadbeef")

    return mocker.patch("ape_solidity.compiler.add_commit_hash", side_effect=_add_commit_hash)


@pytest.mark.parametrize(
    ("pragma", "expected"),
    (
        ("0.8.28", EXACT_VERSION),
        ("=0.8.28", EXACT_VERSION),
        ("=0.8.28 >=0.8.0", EXACT_VERSION),
        ("0.8.28 || 0.8.28", EXACT_VERSION),
        ("^0.8.28", None),
        (">=0.8.0", None),
        ("0.8", None),
        ("0.8.28 || 0.8.27", None),
        ("=0.8.28 =0.8.27", None),
    ),
)
def test_pragma_exact_version(pragma, expected):
    spec = get_pragma_spec_from_str(f"pragma solidity {pragma};")
    assert spec is not None
    assert spec.exact_version == expected


def test_config_artifact_base_url_defaults_to_none(project, compiler):
    config = compiler.get_config(project=project)
    assert config.artifact_base_url is None


def test_config_reads_artifact_base_url(project, compiler):
    with project.temp_config(solidity={"artifact_base_url": MIRROR_URL}):
        config = compiler.get_config(project=project)
        assert config.artifact_base_url == MIRROR_URL


def test_available_versions_passthrough_without_mirror(compiler, mocker):
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        return_value=[EXACT_VERSION],
    )
    _clear_compiler_caches(compiler)

    assert compiler.available_versions == [EXACT_VERSION]
    listing.assert_called_once_with(artifact_base_url=None)


def test_available_versions_lists_from_mirror_when_browsable(project, compiler, mocker):
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        return_value=[EXACT_VERSION],
    )
    _clear_compiler_caches(compiler)

    with project.temp_config(solidity={"artifact_base_url": MIRROR_URL}):
        assert compiler._get_available_versions(project=project) == [EXACT_VERSION]
        assert compiler._listing_failed(project=project) is False
        assert compiler._using_artifact_mirror(project=project) is True

    listing.assert_called_with(artifact_base_url=MIRROR_URL)


def test_available_versions_falls_back_when_mirror_listing_raises(project, compiler, mocker):
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        side_effect=SolcInstallationError("mirror is not browsable"),
    )
    _clear_compiler_caches(compiler)

    with project.temp_config(solidity={"artifact_base_url": MIRROR_URL}):
        assert compiler._get_available_versions(project=project) == []
        assert compiler._listing_failed(project=project) is True

    listing.assert_called_with(artifact_base_url=MIRROR_URL)


def test_available_versions_lists_when_env_mirror_set(compiler, mocker, monkeypatch):
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        return_value=[EXACT_VERSION],
    )
    monkeypatch.setenv("SOLCX_ARTIFACT_BASE_URL", MIRROR_URL)
    _clear_compiler_caches(compiler)

    assert compiler.available_versions == [EXACT_VERSION]
    listing.assert_called_once_with(artifact_base_url=None)


def test_install_solc_passthrough_without_mirror(compiler, mocker):
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        return_value=EXACT_VERSION,
    )

    compiler._install_solc(EXACT_VERSION)

    install.assert_called_once_with(EXACT_VERSION, show_progress=True, artifact_base_url=None)


def test_install_solc_passthrough_with_mirror(project, compiler, mocker):
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        return_value=EXACT_VERSION,
    )

    with project.temp_config(solidity={"artifact_base_url": f"{MIRROR_URL}/"}):
        compiler._install_solc(EXACT_VERSION, project=project)

    install.assert_called_once_with(
        EXACT_VERSION, show_progress=True, artifact_base_url=f"{MIRROR_URL}/"
    )


def test_config_artifact_base_url_overrides_env(project, compiler, mocker, monkeypatch):
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        return_value=EXACT_VERSION,
    )
    monkeypatch.setenv("SOLCX_ARTIFACT_BASE_URL", "https://env.example/solc-mirror")

    with project.temp_config(solidity={"artifact_base_url": MIRROR_URL}):
        compiler._install_solc(EXACT_VERSION, project=project)
        assert compiler._resolved_artifact_base_url(project=project) == MIRROR_URL

    install.assert_called_once_with(EXACT_VERSION, show_progress=True, artifact_base_url=MIRROR_URL)


def test_mirror_mode_installs_configured_version(compiler, mocker, mock_add_commit_hash, tmp_path):
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        return_value=EXACT_VERSION,
    )
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        return_value=[EXACT_VERSION],
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[],
    )
    project = create_solidity_project(
        tmp_path,
        {
            "NeedsCompiler.sol": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
contract NeedsCompiler {}
"""
        },
        config_yaml=(
            "name: SolidityProject\n"
            "solidity:\n"
            f"  version: {EXACT_VERSION}\n"
            f"  artifact_base_url: {MIRROR_URL}\n"
        ),
    )
    path = project.sources.lookup("contracts/NeedsCompiler.sol")

    actual = compiler.get_version_map((path,), project=project)

    assert COMMIT_VERSION in actual
    install.assert_called_once_with(EXACT_VERSION, show_progress=True, artifact_base_url=MIRROR_URL)
    listing.assert_not_called()
    mock_add_commit_hash.assert_called()


def test_mirror_mode_uses_listed_versions_when_browsable(
    compiler, mocker, mock_add_commit_hash, tmp_path
):
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        return_value=EXACT_VERSION,
    )
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        return_value=[EXACT_VERSION, Version("0.8.20")],
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[],
    )
    project = create_solidity_project(
        tmp_path,
        {
            "Range.sol": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
contract Range {}
"""
        },
        config_yaml=(f"name: SolidityProject\nsolidity:\n  artifact_base_url: {MIRROR_URL}\n"),
    )
    path = project.sources.lookup("contracts/Range.sol")

    actual = compiler.get_version_map((path,), project=project)

    assert COMMIT_VERSION in actual
    listing.assert_called_with(artifact_base_url=MIRROR_URL)
    install.assert_called_once_with(EXACT_VERSION, show_progress=True, artifact_base_url=MIRROR_URL)
    mock_add_commit_hash.assert_called()


def test_mirror_mode_installs_exact_pragma_version(
    compiler, mocker, mock_add_commit_hash, tmp_path
):
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        return_value=EXACT_VERSION,
    )
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        side_effect=SolcInstallationError("mirror is not browsable"),
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[],
    )
    project = create_solidity_project(
        tmp_path,
        {
            "Exact.sol": """// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;
contract Exact {}
""",
            "RangeImport.sol": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
import "./Exact.sol";
contract RangeImport is Exact {}
""",
        },
        config_yaml=(f"name: SolidityProject\nsolidity:\n  artifact_base_url: {MIRROR_URL}\n"),
    )
    path = project.sources.lookup("contracts/RangeImport.sol")

    actual = compiler.get_version_map((path,), project=project)

    assert COMMIT_VERSION in actual
    install.assert_called_once_with(EXACT_VERSION, show_progress=True, artifact_base_url=MIRROR_URL)
    listing.assert_called_with(artifact_base_url=MIRROR_URL)
    mock_add_commit_hash.assert_called()


def test_mirror_mode_uses_installed_version_for_range_pragma(compiler, mocker, tmp_path):
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        side_effect=AssertionError("should use the already installed compiler"),
    )
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        side_effect=SolcInstallationError("mirror is not browsable"),
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[EXACT_VERSION, Version("0.8.20")],
    )
    mocker.patch(
        "ape_solidity.compiler.add_commit_hash",
        side_effect=lambda version: Version(
            f"{Version(str(version).split('+')[0])}+commit.deadbeef"
        ),
    )
    project = create_solidity_project(
        tmp_path,
        {
            "Range.sol": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
contract Range {}
"""
        },
        config_yaml=(f"name: SolidityProject\nsolidity:\n  artifact_base_url: {MIRROR_URL}\n"),
    )
    path = project.sources.lookup("contracts/Range.sol")

    actual = compiler.get_version_map((path,), project=project)

    assert COMMIT_VERSION in actual
    install.assert_not_called()
    listing.assert_not_called()


def test_mirror_mode_range_pragma_without_installed_version_errors(compiler, mocker, tmp_path):
    mocker.patch(
        "ape_solidity.compiler.install_solc",
        side_effect=AssertionError("should not install without an exact version"),
    )
    mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        side_effect=SolcInstallationError("mirror is not browsable"),
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[],
    )
    project = create_solidity_project(
        tmp_path,
        {
            "Range.sol": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
contract Range {}
"""
        },
        config_yaml=(f"name: SolidityProject\nsolidity:\n  artifact_base_url: {MIRROR_URL}\n"),
    )
    path = project.sources.lookup("contracts/Range.sol")

    with pytest.raises(CompilerError, match="Unable to determine an exact Solidity compiler"):
        compiler.get_version_map((path,), project=project)


def test_mirror_mode_missing_pragma_without_installed_version_errors(compiler, mocker, tmp_path):
    mocker.patch(
        "ape_solidity.compiler.install_solc",
        side_effect=AssertionError("should not install latest in mirror mode"),
    )
    mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        side_effect=SolcInstallationError("mirror is not browsable"),
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[],
    )
    project = create_solidity_project(
        tmp_path,
        {
            "MissingPragma.sol": """// SPDX-License-Identifier: MIT
contract MissingPragma {}
"""
        },
        config_yaml=(f"name: SolidityProject\nsolidity:\n  artifact_base_url: {MIRROR_URL}\n"),
    )
    path = project.sources.lookup("contracts/MissingPragma.sol")

    with pytest.raises(SolcInstallError, match="could not be listed"):
        compiler.get_version_map((path,), project=project)


def test_mirror_mode_compile_code_installs_exact_pragma(compiler, mocker, tmp_path):
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        return_value=EXACT_VERSION,
    )
    mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        side_effect=SolcInstallationError("mirror is not browsable"),
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[],
    )
    project = create_solidity_project(
        tmp_path,
        {"Placeholder.sol": "contract Placeholder {}\n"},
        config_yaml=(f"name: SolidityProject\nsolidity:\n  artifact_base_url: {MIRROR_URL}\n"),
    )

    compiler._get_pragma_spec_from_str(
        "pragma solidity =0.8.28; contract Exact {}", project=project
    )

    install.assert_called_once_with(EXACT_VERSION, show_progress=True, artifact_base_url=MIRROR_URL)


def test_get_versions_uses_exact_pragma_in_mirror_mode(compiler, mocker, tmp_path):
    mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        side_effect=SolcInstallationError("mirror is not browsable"),
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[],
    )
    project = create_solidity_project(
        tmp_path,
        {
            "Exact.sol": """// SPDX-License-Identifier: MIT
pragma solidity =0.8.28;
contract Exact {}
"""
        },
        config_yaml=(f"name: SolidityProject\nsolidity:\n  artifact_base_url: {MIRROR_URL}\n"),
    )
    path = project.sources.lookup("contracts/Exact.sol")

    assert compiler.get_versions((path,), project=project) == {"0.8.28"}


def test_default_version_resolution_still_lists_installable_versions(
    compiler, mocker, mock_add_commit_hash, tmp_path
):
    listing = mocker.patch(
        "ape_solidity.compiler.get_installable_solc_versions",
        return_value=[EXACT_VERSION, Version("0.8.20")],
    )
    install = mocker.patch(
        "ape_solidity.compiler.install_solc",
        return_value=EXACT_VERSION,
    )
    mocker.patch.object(
        type(compiler),
        "installed_versions",
        new_callable=mock.PropertyMock,
        return_value=[],
    )
    _clear_compiler_caches(compiler)
    project = create_solidity_project(
        tmp_path,
        {
            "Range.sol": """// SPDX-License-Identifier: MIT
pragma solidity ^0.8.0;
contract Range {}
"""
        },
    )
    path = project.sources.lookup("contracts/Range.sol")

    actual = compiler.get_version_map((path,), project=project)

    assert COMMIT_VERSION in actual
    listing.assert_called()
    assert listing.call_args.kwargs.get("artifact_base_url") is None
    install.assert_called_once_with(EXACT_VERSION, show_progress=True, artifact_base_url=None)
    mock_add_commit_hash.assert_called()
