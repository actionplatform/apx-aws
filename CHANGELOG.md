# Changelog

## v1.0.0-rc.1 — 2026-12-13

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
- **release:** 1.0.0
- import the apx-aws-lambda, apx-aws-amplify and lib aws_ssm histories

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
