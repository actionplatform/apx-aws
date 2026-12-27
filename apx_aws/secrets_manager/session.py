"""The role an `aws-secrets-manager` connection assumes: the one its connect stack made carries the installation's key."""

from __future__ import annotations

from apx_aws.secrets_manager.settings import ROLE_PATH
from apx_aws.shared.account.session import key_from
from apx_aws.shared.naming.installation import suffixed
from apx_aws.shared.secrets.session import AssumedRole


class KeyedRole(AssumedRole):
    """A role named by account ID alone gains the key of the issuer that signs the token."""

    def credentials(self) -> dict[str, str]:
        if self.role.endswith(f":{ROLE_PATH}"):
            self.role = suffixed(self.role, key_from(self.token()))

        return super().credentials()
