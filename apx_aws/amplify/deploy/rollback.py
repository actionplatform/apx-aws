"""Going back: an earlier version built again from its release tag and published the same way."""

from __future__ import annotations

import subprocess
import tarfile
import tempfile
from pathlib import Path

from action_platform.core.context import Context
from action_platform.core.exception import DeployError

from apx_aws.amplify.abc import Publisher, Rollback
from apx_aws.amplify.deploy.hosting import Hosting
from apx_aws.amplify.deploy.spec import Spec


class AmplifyRollback(Rollback):
    def __init__(self, publisher: Publisher) -> None:
        self.publisher = publisher

    def run(
        self, ctx: Context, spec: Spec, hosting: Hosting, to_version: str | None
    ) -> None:
        version = self.version(spec, hosting, to_version)

        with tempfile.TemporaryDirectory(prefix="ap-amplify-") as tmp:
            root = Path(tmp)
            checkout(spec.root, tag_of(ctx.tag, version), root)
            result = self.publisher.publish(spec, hosting, root, version)

        if not result.ok:
            raise DeployError(f"rollback to {version} failed: {result.error}")

    def version(self, spec: Spec, hosting: Hosting, to_version: str | None) -> str:
        app = hosting.apps.find(spec.app_name)
        branch = hosting.branches.find(app, spec.branch) if app else None

        if app is None or branch is None:
            raise DeployError(f"nothing deployed to {spec.branch} to roll back")

        version = to_version or next(iter(branch.versions[1:]), None)

        if not version:
            raise DeployError(
                f"{spec.branch} has no earlier version recorded: deploy the one to go back to"
            )

        return version


def tag_of(current: str, version: str) -> str:
    """The release tag of `version`, in the shape of the one being deployed (`v1.2.3`, `web/v1.2.3`)."""
    if current and "v" in current:
        head = current[: current.rfind("v") + 1]

        return f"{head}{version}"

    return f"v{version}"


def checkout(repo: Path, tag: str, into: Path) -> None:
    """The files of `tag` from the repository's git history, extracted under `into`."""
    archive = into / "release.tar"

    try:
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "archive",
                "--format=tar",
                "-o",
                str(archive),
                tag,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        detail = getattr(e, "stderr", "") or str(e)
        raise DeployError(
            f"cannot read {tag} from the repository to rebuild it: {detail.strip()[:300]}"
        ) from e

    with tarfile.open(archive) as tar:
        tar.extractall(into, filter="data")

    archive.unlink()
