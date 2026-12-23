# Try organization sign-in locally

This guide shows a developer or an admin how to try organization sign-in on their own computer, without a real
Microsoft Entra ID tenant or Google Workspace: realms of the development stack's Keycloak stand in for both, and for
another OpenID Connect provider, with the same claims, so baton checks them exactly as it checks the real ones.

The stand-ins are for development and tests only. The `prod` profile refuses to start with any of their settings,
and their accounts share one password.

## Before you start

- A clone of the repository, `uv`, and Docker (`dev docker up` starts Colima on macOS).
- Ports `5432`, `8080`, and `8000` free on `127.0.0.1`.

## Start the stack

Run these from the repository root. The [development stack's guide](../../deploy/compose/README.md) explains each
command.

```bash
uv run python tools/compose_secrets.py
docker compose -f deploy/compose/compose.yaml up --detach --wait
uv run python tools/compose_database.py
(cd console && npm ci && npx ng build console)
```

Keycloak imports the stand-in realms at its first start. A Keycloak volume from before they existed keeps its old
realms: remove it with `docker compose -f deploy/compose/compose.yaml down --volumes` and start again.

| Realm | Stands in for | Client id | Its secret in `deploy/compose/.runtime/keycloak.env` |
| --- | --- | --- | --- |
| `operator` | The deployment's provider | `baton-console` | `BATON_OPERATOR_CLIENT_SECRET` |
| `0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f` | Acme's Entra ID tenant | `5e8f2a1c-7b3d-4c9e-a0f6-1d2b3c4e5f60` | `BATON_ENTRA_ACME_CLIENT_SECRET` |
| `7d2e9b40-1c55-4f0a-8b6e-2f9d1e3c4a7b` | Another Entra ID tenant | the same | `BATON_ENTRA_OTHER_CLIENT_SECRET` |
| `google` | Google Workspace (`lumen-research.example`) and consumer accounts | `204816537312-baton.apps.googleusercontent.com` | `BATON_GOOGLE_CLIENT_SECRET` |
| `acme-oidc` | Another OpenID Connect provider, with a `groups` claim | `baton` | `BATON_ACME_OIDC_CLIENT_SECRET` |

Every account's password is `BATON_EMULATION_PASSWORD` in the same file. The people and their claims are in
[the realms' guide](../../deploy/keycloak/README.md#the-emulation-realms).

## Point the server at the stand-ins

The stack's `server.env` signs people in at the `operator` realm, the deployment's provider. For organization
sign-in, four settings of the `dev` profile map the stand-ins' issuers. The server also
needs a key ring to keep client secrets; make one once and keep it, because a new key cannot open the secrets
sealed under the old one.

```bash
test -f deploy/compose/.runtime/keyring.env || python3 -c "import base64, secrets; print('PYFLY_BATON_SECRETS_KEYS=local=' + base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b'=').decode()); print('PYFLY_BATON_SECRETS_ACTIVE_KEY=local')" > deploy/compose/.runtime/keyring.env
set -a; . deploy/compose/.runtime/server.env; . deploy/compose/.runtime/database.env; . deploy/compose/.runtime/keyring.env; set +a
export PYFLY_BATON_IDENTITY_EMULATION_ENTRA_AUTHORITY=http://localhost:8080/realms
export PYFLY_BATON_IDENTITY_EMULATION_GOOGLE_ISSUER=http://localhost:8080/realms/google
export PYFLY_BATON_IDENTITY_EMULATION_INSECURE_ISSUERS=localhost
export PYFLY_BATON_IDENTITY_PRIVATE_ISSUERS=localhost
```

| Setting | Why |
| --- | --- |
| `PYFLY_BATON_IDENTITY_EMULATION_ENTRA_AUTHORITY` | An Entra tenant's issuer becomes `<authority>/<tenant id>`, the realm named after the tenant |
| `PYFLY_BATON_IDENTITY_EMULATION_GOOGLE_ISSUER` | Google Workspace's issuer becomes the `google` realm |
| `PYFLY_BATON_IDENTITY_EMULATION_INSECURE_ISSUERS` | The stand-ins answer over plain HTTP |
| `PYFLY_BATON_IDENTITY_PRIVATE_ISSUERS` | They answer on a loopback address, which baton otherwise refuses |

Keep this shell open for the next two steps.

## Create Acme with its admin

1. Read the ID of Omar Haddad's account in the `operator` realm:

   ```bash
   docker compose -f deploy/compose/compose.yaml exec -T keycloak bash -c '/opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 --realm master --user admin --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" && /opt/keycloak/bin/kcadm.sh get users -r operator -q username=omar -q exact=true --fields id --format csv --noquotes'
   ```

2. Create the organization, with Omar as its first admin:

   ```bash
   uv run baton-server bootstrap --slug acme --name "Acme" \
     --admin-issuer http://localhost:8080/realms/operator --admin-subject <the ID from step 1>
   ```

   It prints `organization acme created (…); sign in to the console as <subject> at
   http://localhost:8080/realms/operator to become its admin`.

3. Start the server:

   ```bash
   PYFLY_SERVER_HOST=127.0.0.1 uv run baton-server
   ```

   The loopback address works on Linux too: the stand-ins never call the server. Only chat connectors need
   Keycloak to call it back, which on Linux takes another address
   ([Chat connectors](../../deploy/compose/README.md#chat-connectors)).

4. Open `http://127.0.0.1:8000/`, sign in as `omar` with the emulation password, and you are Acme's admin.

## Sign Acme in through its Entra ID stand-in

1. Open **Organization**, then **Sign-in**, and select **Add a provider**. Choose **Microsoft Entra ID**, and enter
   the directory ID `0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f`, the client ID
   `5e8f2a1c-7b3d-4c9e-a0f6-1d2b3c4e5f60`, and the secret `BATON_ENTRA_ACME_CLIENT_SECRET`. Keep **Security groups**.
2. Select **Test sign-in**, and sign in at the stand-in as `omar@acme.example`. All 6 steps pass.
3. Select **Turn on Acme Entra ID**.
4. Sign out, then open `http://127.0.0.1:8000/sign-in?org=acme`: baton now sends you to the tenant's realm, at
   `http://localhost:8080/realms/0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f`. Omar's account there is not linked to his
   member yet, so baton refuses it until he follows a link
   ([Move members to your provider](move-members-to-your-provider.md)).

From here, every guide of organization sign-in works against the stand-ins. The tenant's accounts include the
cases baton refuses: the guest `vic_partner.example#ext#@acme.example`, `sam2@acme.example` without `xms_edov`, and
`raj@acme.example`, whose token carries a group overage. The other tenant's `omar@acme.example` has Omar's object ID
and email, so only the tenant tells its tokens apart, and baton refuses them.

## Try break-glass with a second factor

The `operator` realm asks for a one-time code only from accounts whose `second_factor` attribute is `on`, and then
puts `otp` in `amr`, which baton accepts as a second factor.

1. In Keycloak's administration console (`http://localhost:8080/admin/`, user `admin`, password
   `KC_BOOTSTRAP_ADMIN_PASSWORD`), open the `operator` realm, then **Users**, then `omar`, and add the attribute
   `second_factor` with the value `on`.
2. Omar's one-time code comes from `BATON_EMULATION_OTP_SECRET`. An authenticator app takes it in Base32:

   ```bash
   python3 -c "import base64, sys; print(base64.b32encode(sys.argv[1].encode()).decode())" "$(grep '^BATON_EMULATION_OTP_SECRET=' deploy/compose/.runtime/keycloak.env | cut -d= -f2-)"
   ```

3. Follow [Sign in as a break-glass admin](sign-in-as-a-break-glass-admin.md).

## Verify a domain locally

baton verifies a domain by looking up its TXT record. Nobody publishes records for `acme.example`, so a local
lookup answers `domain-unverified`. To verify one, run a DNS server you control and name it in
`PYFLY_BATON_IDENTITY_DNS_NAMESERVERS` (`host:port`), as the end-to-end suite does with its own small server in
`e2e/org_sign_in/txt_dns.py`.

## Run the scenarios

The end-to-end suite runs every scenario of organization sign-in against these realms, each on a deployment of its
own, with its own Keycloak and PostgreSQL in containers:

```bash
uv run pytest e2e/org_sign_in
```

## Stop

Stop the server with Ctrl+C, then the stack with `docker compose -f deploy/compose/compose.yaml down` (add
`--volumes` to delete its data).

## See also

[The realms' guide](../../deploy/keycloak/README.md#the-emulation-realms) ·
[The development stack](../../deploy/compose/README.md) ·
[Set up Microsoft Entra ID](set-up-microsoft-entra-id-sign-in.md) ·
[Testing strategy: organization sign-in](../testing/strategy.md#organization-sign-in)
