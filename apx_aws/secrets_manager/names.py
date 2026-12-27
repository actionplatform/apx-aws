"""Where a value lives in Secrets Manager: `ap-<key>/<org>/secretsmanager/<app>/<scope>/<NAME>`."""

from apx_aws.shared.secrets.layout import Layout

LAYOUT = Layout("action-platform", "secret")
