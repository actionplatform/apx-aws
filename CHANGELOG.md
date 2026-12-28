# Changelog

## v1.18.0 — 2026-12-28

### Features
- **rds:** close early public databases and warn about a VPC in another region (#226)
- **lambda:** write the runtime variables of a target a CI job deploys (#186) (#222)

### Bug Fixes
- **lambda:** refuse a stack that publishes its own Lambda versions before the hand-over (#232) (#237)
- **lambda:** finish a stuck rollback before a CI job deploys (#233) (#238)
- **lambda:** publish the handed variables when the code hash is fixed (#231) (#236)
- **lambda:** refuse a release whose functions do not use the runtime parameters (#230) (#235)
- **lambda:** read every resource of the stack when looking for refused roles (#229) (#234)
- **lambda:** finish a rollback stopped by an older role boundary (#210) (#223)
- **account:** do not call the account connected when the keys were not read (#217) (#224)

## v1.17.1 — 2026-12-28

### Bug Fixes
- **lambda:** read the app's configuration from the context (#220)
- **account:** retry a token exchange while STS cannot read the platform's keys (#217) (#218)

### Build
- **deps:** bump the actions group across 1 directory with 5 updates (#122)

## v1.17.0 — 2026-12-28

### Features
- **rds:** offer public databases and join Lambda to private ones (#203) (#211)

### Bug Fixes
- **lambda:** publish a version on every deploy that hands variables (#212) (#213)
- **lambda:** hand every variable of a deploy to the function (#204) (#207)

## v1.16.0 — 2026-12-27

### Features
- **connect:** one role per platform, organization, service and type (#199) (#201)
- **secrets-manager:** add the aws-secrets-manager secrets backend (#194) (#198)

### Bug Fixes
- **sam:** use a private config directory when ~/.aws-sam is not usable (#205)

### Chores
- merge develop into the 1.15.0 sync branch

## v1.15.0 — 2026-12-27

### Features
- **rds:** ask for region, size and network per database (#193) (#195)

### Chores
- **platform:** remove platform.toml (#189) (#190)

## v1.14.0 — 2026-12-27

### Features
- **rds:** add the aws-rds database provider (#187)

## v1.13.0 — 2026-12-27

### Bug Fixes
- **ssm:** keep each platform's secrets under its own path (#180) (#182)
- give each platform its own connect stack and role in an AWS account (#179) (#181)

## v1.12.5 — 2026-12-27

### Bug Fixes
- send project, app, scope and version for an identity token (#174) (#175)
- **amplify:** keep artifacts inside the project root (#172) (#173)
- trust only the platform secrets subject in the SSM connect template (#166) (#169)

## v1.12.4 — 2026-12-26

### Bug Fixes
- build Amplify apps with the allow-listed environment (#165) (#167)

## v1.12.3 — 2026-12-25

### Bug Fixes
- reuse the account's OIDC provider when the secrets stack owns none (#160) (#161)

## v1.12.2 — 2026-12-22

### Bug Fixes
- let the pypi target serve library-production (#155) (#156)

## v1.12.1 — 2026-12-22

### Bug Fixes
- answer pending bindings of a bind-only deploy without sam deploy (#150) (#151)

## v1.12.0 — 2026-12-21

### Features
- **connect:** tag the connect templates' roles and providers with the organization (#143) (#146)
- **ssm:** tag every parameter the secrets backend writes (#144) (#145)
- **lambda:** tag the custom domain's ACM certificate with every label (#141) (#142)

## v1.11.0 — 2026-12-21

### Features
- **amplify:** bind the scope's manual domains to its branch (#137)
- **lambda:** drop a removed domain from the stack and delete its certificate (#134) (#135)

## v1.10.0 — 2026-12-21

### Features
- manage custom domains on the deployed Lambda (#124) (#130)

## v1.9.1 — 2026-12-20

### Refactoring
- send requests through httpx instead of urllib (#125) (#126)

## v1.9.0 — 2026-12-20

### Refactoring
- split oversized modules, classes and functions (#119)
- group modules into context packages (#118)

### Chores
- conform to the library standard (#115)

## v1.8.0 — 2026-12-19

### Features
- **lambda:** readiness check for a docker daemon when the template has an image function (#109) (#110)

## v1.7.0 — 2026-12-19

### Features
- **lambda:** ECR permissions for image functions on a connected account (#104) (#105)

## v1.6.0 — 2026-12-19

### Features
- **lambda:** deploy without samconfig.toml (#97) (#98)

### Tests
- **lambda:** run the derived stack name tests in a fixed directory (#100) (#101)

## v1.5.2 — 2026-12-19

### CI
- skip duplicated test jobs on promotion, release and sync PRs (#90) (#92)
- publish to PyPI when a release tag is pushed (#89) (#91)

## v1.5.1 — 2026-12-19

### Bug Fixes
- **lambda:** keep the repository's samconfig when sam deploy runs on the built template (#84) (#85)

## v1.5.0 — 2026-12-19

### Features
- **amplify:** set the platform's runtime variables on the branch (#79) (#80)

## v1.4.0 — 2026-12-19

### Features
- **lambda:** inject the runtime token into the built template, no app configuration (#74) (#75)

## v1.3.0 — 2026-12-19

### Features
- **lambda:** fail the deploy when template.yaml cannot take the runtime token (#69) (#70)

## v1.2.0 — 2026-12-19

### Features
- **lambda:** hand the platform's runtime token and API url to the function (#64) (#65)

## v1.1.5 — 2026-12-19

### Bug Fixes
- **lambda:** deploy past a REVIEW_IN_PROGRESS stack and name the state a failed first deploy leaves (#60) (#61)

## v1.1.4 — 2026-12-19

### Bug Fixes
- **lambda:** sam deploy passes IAM capabilities and resolves the artifact bucket (#56) (#57)

## v1.1.3 — 2026-12-19

### Bug Fixes
- **lambda:** fail readiness without a region and add a connection default region (#52) (#53)

## v1.1.2 — 2026-12-19

### Bug Fixes
- **lambda:** a connected account needs no samconfig.toml (#48) (#49)
- **lambda:** the deploy workflow is dispatched, never started by a push (#46) (#47)
- align the platform.toml scope with the hosted platform (#44) (#45)

### CI
- publish through workflow_dispatch on the release tag (#42)

### Chores
- **platform:** declare scopes and the deploy target (#42)

## v1.1.1 — 2026-12-15

### Bug Fixes
- **connect:** retain the OIDC provider and create it when the account has none (#37) (#38)

## v1.1.0 — 2026-12-15

### Features
- **lambda:** lock key by stack (#30) (#31)
- **lambda:** function option, version pruning and alias rollback (#28) (#29)

### Bug Fixes
- **lambda:** read the lock key stack from the deploy context (#32) (#33)

## v1.0.2 — 2026-12-15

### Bug Fixes
- **connect:** reuse the OIDC provider the issuer already has in the account (#23) (#24)

## v1.0.1 — 2026-12-14

### Bug Fixes
- **amplify:** name apx-aws in the connect stack hint (#19)

### Docs
- **agents:** forbid AI references (#16) (#17)
- rewrite the README for the three services (#14) (#15)

## v1.0.0 — 2026-12-13

### Breaking Changes
- **naming:** end the organization and the app with -- in new names (#147)
- drop Ruby support from aws/lambda (#144)
- remove the deploy proxy
- **overlay:** aws/lambda for every web language — Node and Spring through the Lambda Web Adapter, Go through aws-lambda-go-api-proxy, Ruby through a Rack call; per-language template.yaml and Makefile

### Features
- aws-ssm secrets backend under apx_aws.ssm (#3) (#7)
- package the aws/lambda target under apx_aws.lambda_ (#1) (#5)
- **secrets:** connect AWS SSM Parameter Store with one click, like AWS Lambda (#2017) (#2019)
- **secrets:** built-in AWS SSM Parameter Store backend (#1948) (#1988)
- **stack:** let several scopes share one stack (#1940) (#159)
- **deploy:** map each scope to a samconfig environment and a Stage value (#157) (#158)
- **observe:** read the stack's logs, alarms and traces (#154) (#155)
- **deploy:** stop before sam deploy when the build holds a .node file (#151)
- **readiness:** refuse a Node app whose lockfile shows native addons (#151)
- **diagnose:** report the resources deleting the scope removes (#19)
- **diagnose:** report the resource types of the scope's stack (#148)
- **diagnose:** report the custom domains deleting the scope's branch takes down (#15)
- **connect:** let the deploy role list its own Amplify apps' domains (#142)
- **diagnose:** report the custom domains the scope's stack owns (#142)
- **sam:** build Python dependencies for the runtime platform.toml names (#134)
- **overlay:** render Runtime from the project's runtime setting (#134)
- **runtimes:** list the Lambda runtimes with their deprecation dates and pin template.yaml's (#134)
- **runtimes:** list the Node versions aws/amplify builds with and pin amplify.yml's nvm use (#12)
- **readiness:** check every language's version against the Lambda runtime
- **readiness:** block a Ruby app newer than the Lambda runtime
- **target:** ap-<org>-<app>-<scope> apps, the platform's labels on the app and branch (#4)
- **naming:** scoped names within the given limits, for every target on the account (#112)
- **connect:** tagging under the prefix conditions, TemplateVersion 4 (#112)
- **naming:** ap-<org>-<app>-<scope> whole, a stack made before keeps its name, and the platform's labels on every resource (#112)
- **deploy:** build with ap-build sam-build where make is missing, as on Windows (#104)
- **target:** build amplify.yml and publish it as a manual deployment per scope (#1)
- **plugin:** the aws-amplify plugin on the connected AWS account (#1)
- **strategies:** report the live alias traffic split after each traffic step (#96)
- **connect:** keep the organizations the stack already trusts when connecting another (#92)
- **connect:** trust several organizations and grant Amplify Hosting (#92)
- **overlay:** deploy PHP, Rust and C# web apps on Lambda (#83)
- **readiness:** read samconfig.toml and template.yaml through ctx.files (#78)
- check_connection assumes the deploy role with the organization's identity (#67)
- **strategies:** version and weighted live alias operations (#61)
- **health:** a Lambda deploy succeeds only once the function answers
- **stack:** a failed deploy names the resource and why
- **plugin:** Connect AWS opens CloudShell with the connect command copied
- **connect:** deploy through an IAM-only stack instead of the proxy
- **overlay:** one template for every language, built by ap-build package
- **shell:** sam output streams to the platform's job log line by line
- **readiness:** aws/lambda says whether a release can reach a stage before the deploy
- **target:** delete drops the stage's stack and, once no stage is left, the app on the proxy
- **target:** the stack is named from the prefix the proxy granted — samconfig.toml's stack_name is not the organization's business
- **proxy:** an app the proxy does not know is registered on the first deploy when the token carries org.manage
- **plugin:** declare proxy_url as an option and the name AWS Lambda — the platform draws the form
- **target:** the proxy url and app come from the platform (ctx.env) when platform.toml does not name them
- **cli:** action-platform aws-lambda proxy health|create|show|grant|delete
- **overlay:** ExecutionRoleArn parameter for a role the proxy created
- **target:** proxy_url + app under [deploy] take credentials from the deploy proxy
- aws and sam run as python -m from the plugin's own dependencies when not on PATH; core 0.17
- role_arn assumes a role with the platform's OIDC token — no access keys
- aws/lambda and aws/amplify deploy targets with overlays, aws.* tools, action-platform aws commands

### Bug Fixes
- **connect:** match every name by <prefix>-* (TemplateVersion 7) (#147)
- **diagnose:** leave the domains out when the account may not read them (#15)
- **overlay:** cfn-lint leaves the runtime list to the runtime checks (#139)
- **lambda:** deploy Ruby and Node on the build host's arch (#137)
- **sam:** build Python dependencies for the template's runtime (#131)
- **credentials:** keep the worker's variables and identity out of aws and sam on the hosted platform (#129)
- **connect:** grant amplify:ListBranches on the branches path (#126)
- **target:** find the scope's branch through its app (#8)
- **labelling:** import emit from action_platform.runtime.logging (#112)
- import logging from action_platform.runtime.logging
- **operations:** deploy_new flags the first deploy behind the live alias (#108)
- **overlay:** exclude web/go/grpc, gRPC cannot run behind API Gateway HTTP API (#100)
- **strategies:** rolling publishes the release, a template without the alias says what is missing, steps log their aws calls (#87)
- **strategies:** a deploy that publishes no new version shifts nothing (#81)
- **naming:** fit the stack so the Lambda function stays within 64 characters (#66)
- **readiness:** an observed stack skips the platform's credentials and permissions
- **target:** refuse an old overlay on a connected account; clear a stack whose delete failed
- **target:** name the stack after the scope; clear a ROLLBACK_FAILED first creation
- **connect:** scope execution roles by IAM path, not by name
- **lambda:** a stack left in ROLLBACK_COMPLETE is deleted before the deploy
- **overlay:** the Ruby recipe drives bundler by environment and leaves the project untouched; the handler passes rubocop and loads its gems through bundler/setup
- **overlay:** the Ruby package leaves puma and rackup out — no native extension, no compiler on the build host
- **overlay:** the layer builds from wheels for arm64/python3.12 on any host, without poetry
- **overlay:** cfn-lint ignores E3031 on the empty ExecutionRoleArn default; sam runs without the telemetry notice
- **shell:** python -m awscli/samcli children see the plugins volume through PYTHONPATH
- **overlay:** lambda_handler imports sorted the way ruff wants

### Refactoring
- extract apx_aws.shared and move the aws/amplify target onto it (#2) (#6)
- **readiness:** read declared versions from the core and check template.yaml runs the runtime setting (#134)
- one ABC per responsibility, the target composes them
- **shell:** no plugins volume to carry into a child — AP_PLUGINS_DIR is gone from the core
- apx-aws-lambda — only the aws/lambda target, tools as aws_lambda_<name>

### Docs
- aws/lambda refuses Node apps with native addons (#151)
- **readme:** readable names, the old ones kept, the labels and TemplateVersion 4 (#112)
- **overlay:** build and deploy from Windows, and the IAM steps in PowerShell (#104)

### Tests
- **native:** cover the lockfile refusal, a pure-JS app and a built .node file (#151)
- **overlay:** read the rendered template as UTF-8, as Windows does not by default (#112)
- **target:** deploy, readiness, rollback and the build against a fake aws (#1)
- **target:** delete — other stage alive, last stage, no org.manage
- **target:** --stack-name follows the granted prefix
- **proxy:** registration on the way, and the refusal when the token may not
- **shell:** the child env
- **target:** proxy named by the platform
- **shell:** telemetry off in every child env
- **shell:** module_env carries the plugins dir
- **proxy:** client, target and handler decisions

### Build
- require action-platform 0.88.0 (#9) (#10)
- require apx-aws-lambda 3.0.0 for collision-free names (#18) (#21)
- **deps:** require action-platform 0.40.0 for the target operations contract (#61)
- role_arn needs action-platform 0.17

### CI
- enforce service independence with import-linter and test the entry points (#4) (#8)
- render and build the overlay for python and node on windows-latest (#104)
- lint the overlay for every language and the connect template
- explicit ruff rule set
- publish to PyPI on release with trusted publishing; code quality on pull requests

### Style
- **overlay:** tools formatted like the generated repository lints them
- import order

### Chores
- import the apx-aws-lambda, apx-aws-amplify and lib aws_ssm histories
