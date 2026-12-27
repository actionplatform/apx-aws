# apx-aws

AWS for Action Platform. One package, five plugins:

| Plugin | Provides | Entry point |
|--------|----------|-------------|
| `aws-lambda` | the `aws/lambda` deploy target (SAM) | `apx_aws.lambda_:AwsLambdaPlugin` |
| `aws-amplify` | the `aws/amplify` deploy target (Amplify Hosting, one branch per scope) | `apx_aws.amplify:AwsAmplifyPlugin` |
| `aws-ssm` | the `aws-ssm` secrets backend (SSM Parameter Store, `SecureString` under the platform's own path) | `apx_aws.ssm:SsmBackend` |
| `aws-secrets-manager` | the `aws-secrets-manager` secrets backend (AWS Secrets Manager, under the platform's own path) | `apx_aws.secrets_manager:SecretsManagerBackend` |
| `aws-rds` | the `aws-rds` database provider (one Amazon RDS for PostgreSQL instance per app and scope) | `apx_aws.rds:RdsProvider` |

## Install

```bash
action-platform plugin install aws-lambda
action-platform plugin install aws-amplify
action-platform plugin install aws-ssm
action-platform plugin install aws-secrets-manager
action-platform plugin install aws-rds
```

Or from PyPI, next to the CLI: `pip install apx-aws`. Requires Python 3.11+ and `action-platform>=0.116.0`. The AWS CLI, SAM CLI and boto3 install with the package.

## Connect an AWS account

Each plugin connects through a CloudFormation stack that you deploy once from AWS CloudShell. The platform authenticates with OIDC, so no access keys are stored. The plugin shows the command to paste, and the connection takes the account ID the command prints.

| Stack | Template | Role | Used by |
|-------|----------|------|---------|
| `action-platform-connect-<key>` | `apx_aws/shared/connect/deploy.yaml` | `ActionPlatformDeploy-<key>` | `aws/lambda` and `aws/amplify` |
| `action-platform-secrets-<key>` | `apx_aws/ssm/connect.yaml` | `ActionPlatformSecrets-<key>` | `aws-ssm` |
| `action-platform-secrets-manager-<key>` | `apx_aws/secrets_manager/connect.yaml` | `ActionPlatformSecretsManager-<key>` | `aws-secrets-manager` |
| `action-platform-databases-<key>` | `apx_aws/rds/connect.yaml` | `ActionPlatformDatabases-<key>` | `aws-rds` |

`<key>` is the first 12 hexadecimal characters of the SHA-256 of the platform's host (`printf %s platform.example.com | sha256sum | cut -c1-12`). The command computes it, so nobody types it.

The stacks deploy to `us-east-1` and trust the organizations already listed on the stack. An OIDC provider that another stack created for the same issuer is reused, since AWS allows one per URL. The command stops at the first step that fails.

### Several platforms and organizations in one account

- **Several organizations of one platform** share its stack: run the command once from each organization, and it keeps the ones the stack already trusts.
- **Several platforms** each get their own stack, role, boundary (`ActionPlatformAppBoundary-<key>`) and OIDC provider. The command never updates a stack whose `IssuerUrl` is another platform's.
- **A stack made before the names had a key** (`action-platform-connect`, `action-platform-secrets`) stays with the platform in its `IssuerUrl`: that platform's command updates it in place and keeps its names.

The connection takes the account ID in every case. The plugin assumes the role without a key first and, when AWS refuses it, the one with the platform's key.

Secrets live at `/action-platform-<key>/<app>/<scope>/<NAME>`, and the role of a platform reaches only that path. A stack made before keeps `/action-platform/<app>/<scope>/<NAME>` and its role reaches `/action-platform/*`, which does not include the paths with a key. Deleting such a stack and connecting again gives the platform the new path: set its secrets again.

The names of the resources a deploy creates come from the organization and app slugs (`ap-<org>--<app>--<scope>`), not from the platform. Two platforms must not deploy an app with the same organization and app slugs to the same account and region.

Without a deploy role, the plugins fall back to the AWS CLI credential chain (SSO, profile, instance role).

Running the connect command again updates the stack in place and keeps its organizations and OIDC provider. Two connections need that rerun for the databases of `aws-rds` (press **Connect AWS** on the connection and run the command):

| Connection | `TemplateVersion` | Needed for | Works without it |
|------------|-------------------|------------|------------------|
| Amazon RDS | `2` | new public databases, and new private ones without `security_groups` given | databases that exist, and new private ones with `security_groups` |
| AWS Lambda | `13` | a function that joins the VPC of a private database created from 1.16.0 on | every other deploy, one of an app with an older private database included |

A connection made before a release that widens the deploy role (1.7.0 adds ECR for image functions) needs that rerun: readiness fails on `aws.permissions`, names the denied actions and says to rerun `action-platform aws-lambda connect` in AWS CloudShell.

### Update an existing secrets stack

The secrets role trusts only the subject `org:<slug>:platform:secrets` of each organization on the stack. A stack whose `TemplateVersion` output is below `4` still trusts every subject of those organizations.

Update in this order:

1. Upgrade the platform to a version that signs the secrets backend's tokens with that subject (actionplatform/action-platform#2920) and serves this template. A stack updated before that refuses the platform.
2. Open the AWS SSM Parameter Store connection under Secrets, copy its command and run it again in AWS CloudShell. The stack updates in place and keeps its organizations and OIDC provider.
3. Check that the `TemplateVersion` output of the `action-platform-secrets` stack is `4` or higher.

### Secrets on aws-secrets-manager

Each value is one secret named `action-platform-<key>/<app>/<scope>/<NAME>`, up to 64 KB, encrypted with the account's `aws/secretsmanager` key. The connection takes the account ID; `region` defaults to `us-east-1`. AWS bills each secret per month.

Deleting a value schedules the secret for deletion with a 30 day recovery window. Writing the same name within the window restores the secret and writes the new value; the previous version stays in AWS as `AWSPREVIOUS`. The connection test creates one secret under `_check/` and deletes it at once.

The `ActionPlatformSecretsManager-<key>` role reaches only `action-platform-<key>/*`:

| Action | Limit |
|--------|-------|
| `secretsmanager:CreateSecret`, `GetSecretValue`, `PutSecretValue`, `DescribeSecret`, `DeleteSecret`, `RestoreSecret`, `TagResource` | the path above; deleting without a recovery window only under `_check/` |
| `secretsmanager:ListSecrets` | names and metadata of every secret, since AWS does not scope this action |

### Image functions

A function with `PackageType: Image` deploys with no configuration: `sam deploy --resolve-image-repos` keeps its ECR repository in a companion stack (`<stack>-<hash>-CompanionStack`). The deploy role may create, push to and delete only repositories whose `AwsSamCliCompanionStack` tag starts with the app's prefix; readiness simulates those actions only when the built template has an image function. `sam build` builds the image with docker, so the machine or worker that deploys needs a reachable docker daemon: readiness (`tool.docker`) and the deploy's preflight check it for a template with an image function only, and fail naming the cause and what to do (start a daemon, point `DOCKER_HOST` at one, or give the worker one).

## aws/lambda options

Set under `[deploy]` in `platform.toml`; `function` can also be set per scope under `[deploy.scopes.<scope>]`.

| Option | Default | Effect |
|--------|---------|--------|
| `function` | `<stack>-api` | The function that owns the `live` alias. Alias operations, health metrics, rollback, the description label and the permissions check use it. Set it when the template names the function differently, for example exactly like the stack. A name longer than 64 characters is refused. With an explicit name, the permissions check does not simulate the overlay's `<stack>-ApiFunctionRole`. |
| `prune_versions` | `false` | After a successful deploy, delete the versions below the live one that no alias references, for every function of the stack that has an alias. In the `prod` samconfig environment, the version just below live is also kept. Aliases are read again before each delete. A failure is logged and never fails the deploy. With an alias strategy, pruning runs in `retire_old`, after the routing is cleared. |
| `health` | `/health` | Path appended to the stack's `ApiUrl` output and requested after a deploy. Set it to a path the app answers, or to an empty string to skip the request. |

Rollback depends on the stack status:

- `CREATE_FAILED` or `UPDATE_FAILED`: `aws cloudformation rollback-stack`. A target version is refused.
- Any other `*_COMPLETE` status except `ROLLBACK_COMPLETE` and `DELETE_COMPLETE`: the `live` alias points at the version before the one it serves, or at `to_version`, which must be a published Lambda version number. The template needs `AutoPublishAlias: live`.
- Any other status: refused.

A scope that `[deploy.scopes]` does not map uses the `default` samconfig environment (`prod` only for the scope named `prod`) and passes its own name as `Stage`. Map `config_env` and `stage` for a scope such as `prod-lambda`.

## samconfig.toml is optional on aws/lambda

A repository needs no `samconfig.toml`. Without one the stack is the connected account's name, else `<app>-<scope>`; the region comes from `region` under `[deploy]` (or the connection); the deploy passes `--resolve-s3`, `--resolve-image-repos` when the built template has a `PackageType: Image` function, and the capabilities the built template needs (`CAPABILITY_IAM` for IAM or SAM resources, `CAPABILITY_NAMED_IAM` for named IAM resources, `CAPABILITY_AUTO_EXPAND` for a macro other than the SAM transform). A `samconfig.toml` that exists still wins: its stack name, bucket, image repositories and capabilities are kept, and the deploy only adds a capability it lacks.

## Custom domains on aws/amplify

The manual hostnames of the scope reach the target on every deploy. Each becomes an Amplify domain association whose subdomain is routed to the scope's branch (an association routed to another branch is pointed at the scope's), and the deploy answers one entry per hostname:

- `pending`: the certificate is being requested or validated; the entry carries the certificate's validation CNAME for the platform to write in the domain's DNS zone
- `active`: the certificate is validated; the entry's `target` is the host the hostname's CNAME points at
- `failed`: Amplify refused the hostname or the association failed, with its reason

A pending domain is bound again by the redeploys the platform queues. A hostname Amplify refuses never fails the deploy. The deploy role needs `amplify:CreateDomainAssociation`, `amplify:GetDomainAssociation` and `amplify:UpdateDomainAssociation`.

## Databases on aws-rds

Each app and scope gets its own Amazon RDS for PostgreSQL instance, named `ap-<key>-<app>-<scope>-<hash>`. The provider needs a platform that hands it an identity token for the subject `org:<slug>:platform:databases`.

The connection asks for `account` alone, the account ID the connect command prints. Each database is asked for the rest when it is created, all of it optional:

| Option | Default | Effect |
|--------|---------|--------|
| `region` | `us-east-1` | Where the instance is created. |
| `instance_class` | `db.t4g.micro` | The size of the instance. |
| `subnet_group` | the default VPC | Private databases only. An existing DB subnet group. |
| `security_groups` | a group of the database's own | Private databases only. Existing security group ids, comma separated. |

A connection made before 1.15.0 may still hold these values. They are used where a database has none of its own; a public database ignores the subnet group and the security groups. While the connection names either of them and every app can join a VPC, a new database is private by default.

What an instance is created with: 20 GB of encrypted `gp3` storage, deletion protection, and RDS's default backups (one day). The database user is the instance's master user. PostgreSQL 15 or later is required, because RDS then refuses connections without TLS by default; `DATABASE_URL` carries `sslmode=require`.

An instance that exists is never modified or created again. Size, storage, backups and versions are changed in AWS. An instance that was deleted outside the platform reads as an error and is not replaced by an empty one.

Deleting a database turns deletion protection off, takes the final snapshot `<instance>-final-<UTC time>` and deletes the instance. If RDS refuses, protection is turned on again. The snapshot stays in the account, and is billed, until someone deletes it. The security group the database had of its own is deleted too. An instance RDS cannot snapshot (`failed`, `incompatible-network`, `incompatible-restore`) is not deleted.

### Public and private databases

| | Public (the default) | Private |
|---|---|---|
| Address | public, in the default VPC of the region, which must exist | only inside its VPC: the one of `subnet_group`, else the default VPC |
| Security group | one of its own: TCP 5432 from the app's fixed addresses, or **from any address** (`0.0.0.0/0` and `::/0`) when the app has none | the `security_groups` given, else one of its own that lets its members in on TCP 5432 |
| Reached from | anywhere the group allows | an `aws/lambda` app: the deploy puts its functions in the VPC of a database created from 1.16.0 on |

Apps on `aws/lambda` and `aws/amplify` have no fixed address, so a public database for one of them is open to any address and is protected by its password and TLS. The addresses are read once, when the database is created: a change of the app's addresses afterwards does not change the group.

The group of a database is named after its instance and tagged like it. The provider never changes a security group or a rule it did not create, and creates no subnet, route or NAT gateway. When something still uses the group while the database is deleted, the database goes, the group stays and the platform says so: delete the database again once nothing uses it. A Lambda function keeps using the group until neither it nor any of its published versions is in the VPC, and AWS then takes up to 20 minutes to let go.

### Functions in the VPC of a private database

A deploy of `aws/lambda` that carries the database's network writes `VpcConfig` into the built template, never the tracked one, for every function that declares none of its own. The function and the database must be in the same region. The platform hands the network only for databases created from 1.16.0 on: an app with an older private database never joins by itself and keeps the `VpcConfig` its template declares, if any.

- A function in a VPC has no outbound internet unless its subnets route through a NAT gateway, which the platform does not create. The deploy logs a warning.
- The functions take the subnets of the instance, 16 at most and spread over their zones, without the ones in `use1-az3`, which AWS says not to use with Lambda, and its security groups, 5 at most. With `security_groups` of your own, one of them must let its own members in on TCP 5432, as the VPC's default group does.
- SAM gives the role it creates the `AWSLambdaVPCAccessExecutionRole` policy, and the deploy adds it to a role the template creates and the function names with `!GetAtt`. A role from outside the template needs it beforehand.
- A function with `AutoPublishAlias` also gets the variable `AP_NETWORK`, a digest of the network, so that joining, changing or leaving it publishes the version the alias serves.
- A later deploy without the network takes the functions out of the VPC. Their role keeps the policy, because Lambda deletes its network interfaces with that role after the function left. The stack output `ActionPlatformVpcFunctions` names the functions that are or were in a VPC.
- Rolling the `live` alias back to a version from before the join runs that version outside the VPC, where it does not reach the database.
- Functions of a nested application do not join. A Lambda@Edge function cannot be in a VPC and is not recognized: keep it in a stack of its own.

### TLS and the certificate

`DATABASE_URL` carries `sslmode=require`: the connection is encrypted and the server's certificate is not verified by libpq, psycopg, asyncpg, pgx, postgres.js and Prisma's own engine, which connect as they are.

Node's `pg` verifies the certificate with `sslmode=require`, and so does what connects through `pg`. An `ssl` object next to a `connectionString` that carries `sslmode` is dropped, so use one of these:

- Verify it, with the [RDS CA bundle](https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/UsingWithRDS.SSL.html) in the app: add `sslrootcert=<path to the bundle>` to the URL, start Node with `NODE_EXTRA_CA_CERTS=<path to the bundle>`, or remove `sslmode` from the URL and pass `ssl: { ca }`.
- Encrypt without verifying, as libpq does: `uselibpqcompat=true&sslmode=require` in the URL.

### IAM

The `ActionPlatformDatabases-<key>` role reaches only instances and snapshots named `ap-<key>-*`:

| Action | Limit |
|--------|-------|
| `rds:CreateDBInstance` | PostgreSQL, encrypted, tagged as managed by the platform, with RDS's default parameter and option groups |
| `rds:DescribeDBInstances`, `rds:AddTagsToResource`, `rds:CreateDBSnapshot` | the names above |
| `rds:ModifyDBInstance`, `rds:DeleteDBInstance` | the names above, tagged as managed by the platform; modify only switches deletion protection and, around a deletion, the security groups |
| `rds:DescribeDBSubnetGroups`, `ec2:DescribeSecurityGroups`, `ec2:DescribeVpcs` | read only |
| `ec2:CreateSecurityGroup`, `ec2:CreateTags` | named `ap-<key>-*` and tagged as managed by the platform; tags only as the group is created |
| `ec2:AuthorizeSecurityGroupIngress`, `ec2:DeleteSecurityGroup` | the groups with that name and tag |
| `iam:CreateServiceLinkedRole` | `AWSServiceRoleForRDS`, which the first instance of an account needs |

## Layout

```
apx_aws/
  shared/    account/ (connect, sessions, STS), secrets/ (assumed role, layout, check), naming/ (names, labels, ARNs), runtime/ (shell, files, health)
  lambda_/   deploy/ (target, SAM build), checks/, observe/, tools/ (CLI and MCP), overlays
  amplify/   deploy/ (target, buildspec, hosting), checks/
  ssm/       aws-ssm backend, store, paths, connect stack
  secrets_manager/ aws-secrets-manager backend, store, connect stack
  rds/       aws-rds provider, instances, security groups, network, naming, check, connect stack
```

`import-linter` enforces two rules (see `[tool.importlinter]` in `pyproject.toml`):

- The services `lambda_`, `amplify`, `ssm`, `secrets_manager` and `rds` are independent: none imports another.
- `shared` knows no service: it imports none of them.

## Runtime token on aws/lambda

Nothing to configure. Every deploy the platform runs hands the function `AP_RUNTIME_TOKEN` and `AP_API_URL`: after `sam build` the target adds the parameters `ApRuntimeToken` (`NoEcho`) and `ApApiUrl` and the two environment variables to the built template (never to the tracked `template.yaml`), and `sam deploy` reads the values from a private file removed after the deploy, never from the command line. A template that already declares them keeps its own. Needs SAM CLI 1.157 or later.

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
lint-imports
pytest -q
```

## License

Apache-2.0.
