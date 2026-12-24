# Install and verify the server image

This guide shows how to get the baton server image, prove that the baton release workflow built it, and start it.
The server ships only as this image:

```text
ghcr.io/fireflysoftwaresolutions/firefly-baton-server:<version>
```

## Before you begin

- [cosign](https://docs.sigstore.dev/cosign/system_config/installation/) 3.1 or later, the version the release
  workflow signs with.
- Docker or another container runtime, and the [GitHub CLI](https://cli.github.com/) to download the release files.
- The version to install, such as `26.12.0`, from the [CHANGELOG](../../CHANGELOG.md).

## 1. Verify the image's signature

The release workflow signs the image with its own identity, keylessly, and records the signature in Sigstore's
public log. Verify that this workflow, at this tag, signed it:

```bash
VERSION=26.12.0
IMAGE=ghcr.io/fireflysoftwaresolutions/firefly-baton-server:$VERSION
IDENTITY=https://github.com/fireflysoftwaresolutions/firefly-baton/.github/workflows/release.yml@refs/tags/v$VERSION
ISSUER=https://token.actions.githubusercontent.com

cosign verify --certificate-identity "$IDENTITY" --certificate-oidc-issuer "$ISSUER" "$IMAGE"
```

cosign prints the verified signatures as JSON and exits with `0`; any other identity, or an image changed since it
was signed, fails. Pull and run the image by the digest it printed, so you run exactly what you verified.

## 2. Verify its software bill of materials

The SBOM lists every package in the image, in SPDX JSON, attested by the same identity:

```bash
cosign verify-attestation --type spdxjson \
  --certificate-identity "$IDENTITY" --certificate-oidc-issuer "$ISSUER" "$IMAGE"
```

The same SBOM is a file of the GitHub release, `firefly-baton-server-<version>.spdx.json`, for your vulnerability
scanner.

## 3. Verify the release files

The GitHub release holds the client wheels and sdists, the CLI's requirements file and install scripts, the
integration files, the SBOM, the image's digest (`firefly-baton-server-<version>.image.txt`), `SHA256SUMS`, and its
signature `SHA256SUMS.sigstore.json`:

```bash
gh release download "v$VERSION" --repo fireflysoftwaresolutions/firefly-baton --dir "baton-$VERSION"
cd "baton-$VERSION"
cosign verify-blob --bundle SHA256SUMS.sigstore.json \
  --certificate-identity "$IDENTITY" --certificate-oidc-issuer "$ISSUER" SHA256SUMS
shasum -a 256 --check SHA256SUMS
```

On Linux, `sha256sum --check --strict SHA256SUMS` does the same as `shasum`. Every file must read `OK`.

Each file that `SHA256SUMS` lists also has a build provenance attestation, which says that baton's release workflow
built it from the tag's commit, on a runner GitHub hosts. Check them all:

```bash
awk '{print $2}' SHA256SUMS | while read -r file; do
  gh attestation verify "$file" --repo fireflysoftwaresolutions/firefly-baton --deny-self-hosted-runners \
    --signer-workflow fireflysoftwaresolutions/firefly-baton/.github/workflows/release.yml \
    --source-ref "refs/tags/v$VERSION"
done
```

## 4. Start the server

The image runs `baton-server` as user `10001`, serves the API, the console, and `/mcp` on port `8080`, and answers
health on its management port, `9090`. It carries the contract documents and the built console; give it the rest
from the environment:

```bash
docker run --detach --name baton --publish 8080:8080 --env-file baton.env "$IMAGE"
```

`baton.env` holds the settings of [Configure the server](../operations.md#configure-the-server): at least the public
URL, the database as `baton_app`, the console's OpenID Connect client, and the secret store's key ring, which the
`prod` profile needs to start. The image checks its own health every 30 seconds through
`http://127.0.0.1:9090/actuator/health`.

The database must be installed and at the release's migration revision first; see
[Deploy baton](deploy.md#3-prepare-the-database) for a new deployment and [Upgrade a deployment](upgrade.md) for an
existing one.

## See also

[Deploy baton](deploy.md) · [Release a version](release.md) · [Configuration reference](../reference/configuration.md) ·
[Monitor a deployment](monitor.md)
