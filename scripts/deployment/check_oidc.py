"""Check GitHub's emitted claims before AWS independently verifies the signed JWT."""
import base64
import json
import os
import sys
import urllib.parse
import urllib.request

SUBJECT = "repo:Luzugamer@178255475/FinalAppsNube@1481354913:ref:refs/heads/main"


def validate_claims(claims: dict) -> None:
    expected = {"iss": "https://token.actions.githubusercontent.com", "aud": "sts.amazonaws.com",
                "sub": SUBJECT, "repository": "Luzugamer/FinalAppsNube", "repository_id": "1481354913",
                "repository_owner_id": "178255475", "ref": "refs/heads/main"}
    if any(claims.get(key) != value for key, value in expected.items()):
        raise ValueError("GitHub OIDC claims differ from the approved repository and main branch")
    if claims.get("event_name") not in {"push", "workflow_dispatch"}:
        raise ValueError("This event may not request deployment access")


def check() -> None:
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        raise ValueError("The GitHub OIDC request must use HTTPS")
    separator = "&" if parsed.query else "?"
    request = urllib.request.Request(url + separator + "audience=sts.amazonaws.com",
        headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            token = json.load(response)["value"]
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        validate_claims(claims)
    except Exception:
        raise RuntimeError("OIDC preflight failed; review the repository claim format and job permissions. No token was logged.") from None
    print("OIDC claims match the approved repository IDs and main branch.")


if __name__ == "__main__":
    try:
        check()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
