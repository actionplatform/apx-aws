"""`aws` and `curl` for the connect commands: an account kept in the JSON file FAKE_ACCOUNT, no network."""

import json
import os
import sys
from pathlib import Path

import jmespath

STATE = Path(os.environ["FAKE_ACCOUNT"])


def flag(args: list[str], name: str) -> str:
    return args[args.index(name) + 1] if name in args else ""


def show(answer: dict, args: list[str]) -> None:
    found = jmespath.search(flag(args, "--query"), answer)

    if isinstance(found, list):
        print("\t".join(str(item) for item in found))
    else:
        print(found)


def described(state: dict) -> dict:
    return {
        "Stacks": [
            {
                "StackName": name,
                "StackStatus": stack["status"],
                "Parameters": [
                    {"ParameterKey": k, "ParameterValue": v}
                    for k, v in stack["parameters"].items()
                ],
            }
            for name, stack in state["stacks"].items()
        ]
    }


def provider(url: str) -> str:
    return f"arn:aws:iam::123456789012:oidc-provider/{url.removeprefix('https://')}"


def deploy(state: dict, args: list[str]) -> None:
    name = flag(args, "--stack-name")
    given = args[args.index("--parameter-overrides") + 1 :]
    parameters = dict(item.split("=", 1) for item in given)
    before = state["stacks"].get(name, {})
    own = before.get("provider", "")

    if parameters["OidcProviderArn"]:
        own = ""
    elif not own:
        own = provider(parameters["IssuerUrl"])

        if own in state["providers"]:
            sys.exit("EntityAlreadyExists")

        state["providers"].append(own)

    status = "UPDATE_COMPLETE" if before else "CREATE_COMPLETE"
    state["stacks"][name] = {
        "status": status,
        "parameters": parameters,
        "provider": own,
    }


def run(state: dict, args: list[str]) -> None:
    command = " ".join(args[:2])
    name = flag(args, "--stack-name")

    if command in state.get("refused", []):
        sys.exit(f"AccessDenied: {command}")

    if command == "cloudformation describe-stacks":
        show(described(state), args)
    elif command == "cloudformation describe-stack-resources":
        own = state["stacks"][name].get("provider")
        found = [{"LogicalResourceId": "Provider", "PhysicalResourceId": own}]
        show({"StackResources": found if own else []}, args)
    elif command == "cloudformation delete-stack":
        del state["stacks"][name]
    elif command == "cloudformation deploy":
        deploy(state, args)
    elif command == "iam list-open-id-connect-providers":
        listed = [{"Arn": arn} for arn in state["providers"]]
        show({"OpenIDConnectProviderList": listed}, args)
    elif command == "iam create-open-id-connect-provider":
        state["providers"].append(provider(flag(args, "--url")))
    elif command == "sts get-caller-identity":
        print("123456789012")
    elif command != "cloudformation wait":
        sys.exit(f"unexpected: {command}")


def main() -> None:
    tool, *args = sys.argv[1:]
    state = json.loads(STATE.read_text())
    state["calls"].append([tool, *args])

    try:
        if tool == "aws":
            run(state, args)
        elif state.get("offline"):
            sys.exit(22)
    finally:
        STATE.write_text(json.dumps(state))


main()
