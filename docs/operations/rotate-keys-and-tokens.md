# Rotate keys and tokens

This guide replaces each secret a baton deployment uses, on a schedule or after a leak: people's tokens, the secret
store's key ring, the broker's signing keys, the identity providers' client secrets, and the database passwords.

If a token may be in someone else's hands now, follow the runbook [A token is leaked](runbooks/token-leaked.md) first.

## Tokens people and agents hold

| Token | Lasts | To replace it |
| --- | --- | --- |
| A device token | 90 days, renewed by use | The person runs `baton logout`, which revokes it and removes it from the computer, then `baton login` |
| A connector token | 30 days; baton sends a notice 7 days before the end | The person makes a new one on **My agents**, puts it in the chat app's connector, then revokes the old one there |
| A session token | 12 hours | Nothing: each session gets its own |
| An admin token | 1 hour | Nothing: `baton login --admin` makes a new one when needed |

An admin revokes anyone's device or connector on **Organization**, then **Agents and devices**. A revoked token
stops working on every replica within 5 seconds, and the sessions it started end with it.

## The secret store's key ring

The server seals the client secrets of organizations' identity providers with a key ring it reads from the
environment, never from the database: AES-256-GCM, each secret bound to its organization, its provider, and its
field, so a sealed secret copied to another row does not open. Each stored secret names the key that sealed it. The
`prod` profile refuses to start without a key ring, and without one an admin who adds a provider reads "This
deployment has no key ring for client secrets."

1. Make a new key of 32 random bytes in base64url:

   ```bash
   python3 -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b'=').decode())"
   ```

2. Add it to the ring with a new id, keeping the old key active:

   ```text
   PYFLY_BATON_SECRETS_KEYS=k2026=<the old key>,k2027=<the new key>
   PYFLY_BATON_SECRETS_ACTIVE_KEY=k2026
   ```

   Replace the replicas one at a time. Every replica can now open a secret the new key seals, so nothing the next
   step seals fails to open on a replica that has not changed yet.

3. Make the new key active, keeping the old key in the ring, and replace the replicas one at a time again:

   ```text
   PYFLY_BATON_SECRETS_ACTIVE_KEY=k2027
   ```

   New secrets are sealed with the new key; existing ones still open with the key that sealed them.

4. baton seals every stored secret again under the active key: the hourly job `SecretReseal.run` (at minute 50 on
   the server's clock) opens each live and staged client secret that names another key and seals it again, one
   organization at a time, and journals `identity_provider.secret_resealed` with the fields and the new key's id,
   never the secret. Admins enter nothing again, and their pending changes and running tests still hold. To start
   it at once after the last replica changed, run on the server host:

   ```bash
   baton-server job run SecretReseal.run
   ```

   While the replicas still differ in their active key, a run on one that has not changed seals secrets back under
   the old key, which every replica still opens; the runs after the last replica changed seal them under the new
   one. A run seals at most 200 providers; run it again, or let the next hours finish, until step 5 shows no row
   under the old key. A secret that does not open (its key already left the ring) stays as it is, and the run logs "stored client secret does
   not open; an admin enters it again" with the organization, the provider, the field and the key id; that
   organization's admins enter their provider's client secret again on the console's **Sign-in** page.

5. Check which keys still seal secrets, as the database's superuser (row-level security hides the rows from every
   baton role):

   ```sql
   SELECT secret_key_id, staged_secret_key_id, count(*)
   FROM baton.identity_providers WHERE status <> 'removed' GROUP BY 1, 2;
   ```

6. Remove the old key from the ring only when no row names it any more. A secret whose key left the ring can no
   longer be opened, and that organization's sign-in through its provider stops until an admin enters the secret
   again.

A key id is 1 to 40 letters, digits, dots, dashes, or underscores. The server refuses to start, naming the setting,
when a key is not 32 bytes of base64url or the active key is not in the ring.

## The broker's signing keys

Where chat connectors sign in (`baton.mcp.oauth.enabled`), Keycloak's `baton` realm sends every connector sign-in to
baton's broker, which signs the ID tokens it gives Keycloak with a ring of P-256 keys:
`PYFLY_BATON_BROKER_SIGNING_KEYS` (`key-id=<base64url PKCS#8 DER of a P-256 key>` pairs) and
`PYFLY_BATON_BROKER_ACTIVE_SIGNING_KEY`. baton publishes every key of the ring at `/auth/broker/jwks`, which
Keycloak caches for 10 minutes. To rotate, add the new key to the ring at least 10 minutes before you make it the
active key, and keep the retired key in the ring at least 15 minutes after it last signed. The realm's guide has the
steps: [the Keycloak realms](../../deploy/keycloak/README.md).

## The identity providers' client secrets

| Secret | Where it changes | Then |
| --- | --- | --- |
| The deployment provider's console client (`baton-console`) | Regenerate it at the deployment's provider, such as its Keycloak realm | Set `PYFLY_BATON_OIDC_CLIENT_SECRET` and replace the replicas |
| baton's admin client of the connectors' realm (`baton-resource`) | Regenerate it in the Keycloak realm | Set `PYFLY_BATON_KEYCLOAK_CLIENT_SECRET` and replace the replicas |
| The broker's client (`baton-broker`), where chat connectors are on | Change it in the Keycloak realm's identity provider `baton` | Set `PYFLY_BATON_BROKER_CLIENT_SECRET` to the same value, at least 32 characters, and replace the replicas |
| An organization's own provider | The organization's Entra ID, Google Workspace, or other provider | An admin enters the new secret on **Sign-in**. While the provider is on, the change is staged and applies when a test sign-in passes; while it is off, it applies at once |

People already signed in to the console keep their sessions while the replicas change.

An organization's admins look after their own provider's secret. When they enter one, they give its end date, and
a daily job at 06:07 on the server's clock tells them in time: 30 days before the date and on it, it journals
`identity_provider.secret_ending` and sends every admin of the organization an inbox notice. The **Sign-in** page
shows a notice too. Each names the organization and the provider as the page does (Entra ID, Google Workspace, or
the name an admin gave another provider); for Acme's Entra ID secret ending on March 1, 2027:

| When | Where | Notice |
| --- | --- | --- |
| From 30 days before the end date | The inbox, once; **Sign-in**, until the day before the end date | "Acme's Entra ID secret ends Mar 1, 2027. Sign-in through Entra ID stops then." |
| On the end date, the secret's last day | The inbox and **Sign-in** | "Acme's Entra ID secret ends today. Sign-in through Entra ID stops tomorrow until an admin enters a new one." |
| After the end date | **Sign-in** | "Acme's Entra ID secret ended Mar 1, 2027. Sign-in through Entra ID stops until an admin enters a new one." |

After the end date, sign-in through the provider fails, each refusal journaled with the reason `secret_ended`, until
an admin enters a new secret. A break-glass admin can do that while the organization requires its provider
([Sign in as a break-glass admin](../how-to/sign-in-as-a-break-glass-admin.md)).

## The database passwords

1. Set a new password for the role from your secret manager, as the database's superuser:

   ```sql
   ALTER ROLE baton_app PASSWORD '…';
   ```

2. Put it in `PYFLY_DATA_RELATIONAL_URL` and replace the replicas one at a time.

Do the same for `baton_owner` before the next migration, and for `baton_readonly` and `baton_backup` in the tools
that use them. The `baton_owner` password goes only to the migration job.

## See also

[A token is leaked](runbooks/token-leaked.md) · [Identity and sign-in](../concepts/identity-and-sign-in.md) ·
[Set up Microsoft Entra ID](../how-to/set-up-microsoft-entra-id-sign-in.md#change-the-secret-before-it-expires) ·
[Configuration reference](../reference/configuration.md) · [The PostgreSQL guide](../../deploy/postgres/README.md)
