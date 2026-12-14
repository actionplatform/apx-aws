# apx-aws

AWS for Action Platform. One package, three plugins:

| Plugin | Provides | Entry point |
|--------|----------|-------------|
| `aws-lambda` | the `aws/lambda` deploy target (SAM) | `apx_aws.lambda_:AwsLambdaPlugin` |
| `aws-amplify` | the `aws/amplify` deploy target (Amplify Hosting, one branch per scope) | `apx_aws.amplify:AwsAmplifyPlugin` |
| `aws-ssm` | the `aws-ssm` secrets backend (SSM Parameter Store, `SecureString` under `/action-platform/`) | `apx_aws.ssm:SsmBackend` |

## Install

```bash
pip install apx-aws
```

Requires Python 3.11+ and `action-platform>=0.88.0`. The AWS CLI, SAM CLI and boto3 install with the package.

## Connect an AWS account

Each plugin connects through a CloudFormation stack that you deploy once from AWS CloudShell. The platform authenticates with OIDC, so no access keys are stored. The plugin shows the command to paste, and the connection takes the account ID the command prints.

| Stack | Template | Role | Used by |
|-------|----------|------|---------|
| `action-platform-connect` | `apx_aws/shared/connect/deploy.yaml` | `ActionPlatformDeploy` | `aws/lambda` and `aws/amplify` |
| `action-platform-secrets` | `apx_aws/ssm/connect.yaml` | `ActionPlatformSecrets` | `aws-ssm` |

Both stacks deploy to `us-east-1` and trust the organizations already listed on the stack. An OIDC provider that another stack created for the same issuer is reused, since AWS allows one per URL.

Without a deploy role, the plugins fall back to the AWS CLI credential chain (SSO, profile, instance role).

## Layout

```
apx_aws/
  shared/    connect command, sessions, STS, ARNs, naming, labels, health checks
  lambda_/   aws/lambda target, SAM build, overlays, CLI and MCP tools
  amplify/   aws/amplify target, buildspec, hosting
  ssm/       aws-ssm backend, store, paths, connect stack
```

`import-linter` enforces two rules (see `[tool.importlinter]` in `pyproject.toml`):

- The services `lambda_`, `amplify` and `ssm` are independent: none imports another.
- `shared` knows no service: it imports none of them.

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
lint-imports
pytest -q
```

## License

Apache-2.0.
