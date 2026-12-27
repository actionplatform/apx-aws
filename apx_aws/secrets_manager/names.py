"""Where a value lives in Secrets Manager: `action-platform-<key>/<app>/<scope>/<NAME>`."""

from apx_aws.shared.secrets.layout import Layout

ROOT = "action-platform"
LAYOUT = Layout(ROOT, "secret")
