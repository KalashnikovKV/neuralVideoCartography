#!/usr/bin/env python3
"""The server's side of Key Vault and Blob Storage, with the VM's managed identity.

Runs on the VM with the python3 of Ubuntu and the standard library only:

    azure_rest.py env <vault> <out> [KEY=value ...]
        write the compose .env: the secrets from the vault, then the plain settings given
    azure_rest.py put <account> <container> <blob> <file>
        upload a file (a database backup)
    azure_rest.py get-latest <account> <container> <prefix> <out>
        download the newest blob whose name starts with <prefix>

No key or password for Azure is kept on the VM: a token of the VM's identity comes from the
instance metadata service and lives for minutes. The identity may only read the vault's secrets
and write the backup container (deploy/azure/main.bicep). Secret values are never printed.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from xml.etree import ElementTree

IMDS = "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource="
VAULT_API = "7.4"
STORAGE_API = "2023-11-03"

# The compose variables that are secrets; in the vault their names use dashes (postgres-password).
SECRETS = (
    "POSTGRES_PASSWORD",
    "NVC_ADMIN_PASSWORD",
    "NVC_APP_PASSWORD",
    "NVC_SUPPORT_PASSWORD",
    "RABBITMQ_PASSWORD",
    "REDIS_PASSWORD",
    "GRAFANA_ADMIN_PASSWORD",
)


def secret_name(key: str) -> str:
    return key.lower().replace("_", "-")


def token(resource: str) -> str:
    request = urllib.request.Request(
        IMDS + urllib.parse.quote(resource, safe=""), headers={"Metadata": "true"}
    )
    with urllib.request.urlopen(request, timeout=10) as answer:
        return json.load(answer)["access_token"]


def call(
    url: str,
    bearer: str,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> bytes:
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Authorization", f"Bearer {bearer}")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=300) as answer:
        return answer.read()


def write_env(vault: str, out: str, settings: list[str]) -> None:
    bearer = token("https://vault.azure.net")
    lines = []
    for key in SECRETS:
        url = f"https://{vault}.vault.azure.net/secrets/{secret_name(key)}?api-version={VAULT_API}"
        try:
            value = json.loads(call(url, bearer))["value"]
        except urllib.error.HTTPError as error:
            sys.exit(
                f"{secret_name(key)}: HTTP {error.code} from the vault "
                "(missing? run deploy/azure/server.sh vault-init)"
            )
        if "\n" in value:
            sys.exit(f"{secret_name(key)}: a secret must be one line")
        lines.append(f"{key}={value}")
    lines += settings
    # Written next to the target and renamed: compose never reads half a file.
    folder = os.path.dirname(os.path.abspath(out))
    handle, temporary = tempfile.mkstemp(dir=folder, prefix=".env.")
    with os.fdopen(handle, "w") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write("\n".join(lines) + "\n")
    os.replace(temporary, out)
    print(f"{out}: {len(SECRETS)} secrets from {vault}, {len(settings)} settings")


def blob_url(account: str, container: str, blob: str = "") -> str:
    return f"https://{account}.blob.core.windows.net/{container}/{urllib.parse.quote(blob)}"


def put(account: str, container: str, blob: str, path: str) -> None:
    bearer = token("https://storage.azure.com/")
    with open(path, "rb") as file:
        data = file.read()
    call(
        blob_url(account, container, blob),
        bearer,
        "PUT",
        data,
        {
            "x-ms-version": STORAGE_API,
            "x-ms-blob-type": "BlockBlob",
            "Content-Type": "application/octet-stream",
        },
    )
    print(f"uploaded {container}/{blob} ({len(data)} bytes)")


def get_latest(account: str, container: str, prefix: str, out: str) -> None:
    bearer = token("https://storage.azure.com/")
    query = urllib.parse.urlencode({"restype": "container", "comp": "list", "prefix": prefix})
    listing = ElementTree.fromstring(
        call(
            f"https://{account}.blob.core.windows.net/{container}?{query}",
            bearer,
            headers={"x-ms-version": STORAGE_API},
        )
    )
    # Names carry a UTC timestamp, so the newest is the last in name order.
    names = sorted(name.text or "" for name in listing.iter("Name"))
    if not names:
        sys.exit(f"no blob in {container} starts with {prefix!r}")
    data = call(
        blob_url(account, container, names[-1]), bearer, headers={"x-ms-version": STORAGE_API}
    )
    with open(out, "wb") as file:
        file.write(data)
    print(f"downloaded {container}/{names[-1]} ({len(data)} bytes)")


def main(argv: list[str]) -> None:
    commands = {"env": (write_env, 2), "put": (put, 4), "get-latest": (get_latest, 4)}
    if not argv or argv[0] not in commands or len(argv) - 1 < commands[argv[0]][1]:
        sys.exit(__doc__)
    function, count = commands[argv[0]]
    if argv[0] == "env":
        write_env(argv[1], argv[2], argv[3:])
    else:
        function(*argv[1 : 1 + count])


if __name__ == "__main__":
    main(sys.argv[1:])
