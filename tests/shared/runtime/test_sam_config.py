"""SAM's config directory when `~/.aws-sam` cannot be used."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from apx_aws.shared.runtime import shell

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="needs a user that file modes apply to",
)


@pytest.fixture
def locked(tmp_path: Path):
    paths: list[Path] = []

    def lock(path: Path) -> None:
        path.chmod(0o000)
        paths.append(path)

    yield lock

    for path in paths:
        path.chmod(0o700)


def environment(home: Path) -> dict[str, str]:
    return {"HOME": str(home), "PATH": os.environ["PATH"]}


def assert_private(env: dict[str, str], home: Path) -> None:
    folder = Path(env[shell.SAM_CONFIG_DIR])

    assert home not in folder.parents
    assert os.access(folder, os.R_OK | os.W_OK | os.X_OK)


def test_usable_home_keeps_sam_default(tmp_path: Path) -> None:
    assert shell.SAM_CONFIG_DIR not in shell.module_env(environment(tmp_path))


def test_inaccessible_config_directory(tmp_path: Path, locked) -> None:
    (tmp_path / ".aws-sam").mkdir()
    (tmp_path / ".aws-sam" / "metadata.json").write_text("{}", encoding="utf-8")
    locked(tmp_path / ".aws-sam")

    assert_private(shell.module_env(environment(tmp_path)), tmp_path)


def test_inaccessible_metadata_file(tmp_path: Path, locked) -> None:
    (tmp_path / ".aws-sam").mkdir()
    (tmp_path / ".aws-sam" / "metadata.json").write_text("{}", encoding="utf-8")
    locked(tmp_path / ".aws-sam" / "metadata.json")

    assert_private(shell.module_env(environment(tmp_path)), tmp_path)


def test_unwritable_home(tmp_path: Path, locked) -> None:
    home = tmp_path / "home"
    home.mkdir()
    locked(home)

    assert_private(shell.module_env(environment(home)), home)


def test_env_without_a_home_is_left_alone() -> None:
    assert shell.SAM_CONFIG_DIR not in shell.module_env({"PATH": os.environ["PATH"]})


def test_caller_choice_wins(tmp_path: Path, locked) -> None:
    locked(tmp_path)
    env = {**environment(tmp_path), shell.SAM_CONFIG_DIR: "/chosen"}

    assert shell.module_env(env)[shell.SAM_CONFIG_DIR] == "/chosen"


def test_run_hands_the_directory_to_sam(
    tmp_path: Path, locked, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".aws-sam").mkdir()
    locked(tmp_path / ".aws-sam")
    monkeypatch.setenv("HOME", str(tmp_path))

    out = shell.run(
        [
            sys.executable,
            "-c",
            f"import os; print(os.environ['{shell.SAM_CONFIG_DIR}'])",
        ]
    )

    assert_private({shell.SAM_CONFIG_DIR: out.strip()}, tmp_path)
