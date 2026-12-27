"""Where a value lives in Parameter Store: `/action-platform-<key>/<app>/<scope>/<NAME>`, without the key for a role made before."""

from apx_aws.shared.secrets.layout import Layout, ref_of, tags_of

ROOT = "/action-platform"
LAYOUT = Layout(ROOT, "parameter")
root_of = LAYOUT.root_of
prefix = LAYOUT.prefix
name_of = LAYOUT.name_of

__all__ = ["LAYOUT", "ROOT", "name_of", "prefix", "ref_of", "root_of", "tags_of"]
