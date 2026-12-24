# ADR 0053: The broker signs ES256 on P-256 until a post-quantum signature is usable end to end

- **Status:** Accepted
- **Date:** 2026-12-24
- **Deciders:** Software architect (The Architect); approval: the tech lead (Morpheus). The Security engineer (The
  Keymaker) is consulted on the threats
- **Applies:** ADR 0049 decision 13, C-SSO-18, C-SSO-19
- **Amends:** nothing; it records why [ADR 0049](0049-organization-sign-in-through-its-own-identity-provider.md)
  keeps its curve

## Context

The broker that federates Keycloak to baton (ADR 0049 decision 13) signs a 5-minute ID token for a member, and
Keycloak turns it into the connector token a chat host calls `/mcp` with. The contract fixes the algorithm: the
token is ES256 (`BrokerToken.id_token`), and `getBrokerJwks` publishes keys with `crv` `P-256` and `alg` `ES256`
only (`JsonWebKeySet`). `baton.broker.signing-keys` refuses any other curve at startup (C-SSO-19).

Semgrep's `insufficient-ec-key-size` rule flags every P-256 key the code and the tests generate, and
`tools/compose_secrets.py` suppresses it with the reason that the contract fixes the curve. Security guidance moves
toward larger curves and post-quantum signatures, so the record must say whether v1 keeps P-256, and what makes
baton change it.

**Forces.**

- **Requirements:** a forged broker ID token must not mint a connector token for any member (EP-26 of ADR 0049);
  Keycloak's identity provider validates the token against `getBrokerJwks`; keys rotate with an overlap.
- **What must not change:** the ID token's claims and life (5 minutes), `kid` lookup in the broker's own key set,
  `aud` `baton-broker`, `nonce`, the rotation steps of `deploy/keycloak/README.md`.
- **Constraints:** the scope freeze for v1 (D723); every algorithm has to be accepted by both the signer (PyJWT and
  `cryptography`) and Keycloak's identity provider validation, or no connector signs in at all.
- **Quality attributes:** a signature strength no classical attacker can break during the keys' use; a planned move
  before a quantum attacker can, with nothing to re-sign or re-encrypt afterwards.

## Decision

1. **v1 keeps ES256 on P-256.** The contract, the key ring check and the Keycloak configuration stay as they are.
2. **ES384 is not a step on the way.** P-384 adds classical margin only; the attack that would end P-256, a
   cryptographically relevant quantum computer running Shor's algorithm, ends P-384 as well. Changing the
   contract's `const` values, the key ring, the compose secrets and the realm for no gain against that attack is
   cost without benefit.
3. **The move is to ML-DSA (FIPS 204), when it is usable end to end.** baton changes the broker's algorithm when all
   three hold: JOSE registers an ML-DSA algorithm in an RFC; the signer library baton uses for the broker signs and
   publishes it; and Keycloak's identity provider validation accepts it from a JWKS. The move adds the new key to
   the ring and to `getBrokerJwks` before it signs, as rotation does today, so no connector sign-in breaks.
4. **When it is checked.** The Software architect re-checks the three conditions at every Keycloak major update and
   at least once a year, and plans the move well before the date NIST sets for withdrawing quantum-vulnerable
   signatures.
5. **The scanner finding stays suppressed** in `tools/compose_secrets.py` and the tests that generate P-256 keys,
   with this record as its reason.

## Options considered

| Option | Gains | Costs and risks | Verdict |
| --- | --- | --- | --- |
| A. ES256 on P-256 in v1; ML-DSA once usable end to end | No change under the freeze; 128-bit classical strength; a single planned move to a post-quantum signature | The Semgrep finding stays suppressed with a reason | **Chosen** |
| B. ES384 on P-384 now | Satisfies the scanner; 192-bit classical strength | A contract change (`const` values), a new key ring and realm setting under the freeze; no protection against a quantum attacker; a second move later anyway | Rejected |
| C. ML-DSA now | Post-quantum signatures | PyJWT 2.15.1 has no ML-DSA algorithm; Keycloak's support is unverified; no JOSE registration verified; a token Keycloak cannot validate stops every connector sign-in | Rejected |
| D. ES256 and ML-DSA side by side | A path that survives either failing | Keycloak's identity provider validates one token, so two signatures need two tokens or a nested one; complexity before any of the three conditions holds | Rejected |

## Threats

| Entry point | Threat (STRIDE) | Mitigation |
| --- | --- | --- |
| `getBrokerJwks` (public keys) | Spoofing: an attacker who derives a private key from a published public key forges ID tokens | P-256 resists every classical attack; a derivation needs a quantum attacker, which decision 3 plans for; keys rotate, so a key stays published only while it signs and for 15 minutes after |
| `brokerToken` and the ID token in transit | Spoofing: a forged or replayed ID token | 5-minute life, single-use codes, PKCE S256, `nonce`, `aud` `baton-broker`, `kid` only in the broker's own set (C-SSO-18) |
| The key ring | Tampering: a weaker or foreign key in `baton.broker.signing-keys` | Startup refuses any key that is not P-256 PKCS#8 (C-SSO-19) |

A recorded token gives an attacker nothing later: it is a signature, not a secret, it expires in 5 minutes, and
Keycloak validates it online. Harvesting tokens now therefore does not help a future quantum attacker; only a forgery at
the time of use would, which is why decision 4 watches the time to move.

## Research

| Claim | Version | Source | Checked | Kind |
| --- | --- | --- | --- | --- |
| ES256 is ECDSA on P-256 with SHA-256, ES384 on P-384 with SHA-384 | PyJWT 2.15.1 | `jwt/algorithms.py`, lines 159 and 161 of the installed package | 2026-12-24 | primary |
| PyJWT has no ML-DSA algorithm | PyJWT 2.15.1 | the installed `jwt/algorithms.py`: no ML-DSA entry | 2026-12-24 | primary |
| `cryptography` ships ML-DSA keys | cryptography 51.0.1 | `cryptography.hazmat.primitives.asymmetric.mldsa` imports | 2026-12-24 | primary |
| baton's Keycloak is 26.8.4 and validates the broker's tokens from `getBrokerJwks` | Keycloak 26.8.4 | `deploy/compose/compose.yaml` line 33; `deploy/keycloak/realm-baton.json` (`useJwksUrl`, `validateSignature`) | 2026-12-24 | primary |

Could not verify (no network in this session; re-check before acting on them):

- Whether Keycloak 26.8.4's identity provider validation accepts an ML-DSA JWKS key.
- Whether JOSE has registered ML-DSA algorithms in an RFC (an IETF draft for ML-DSA in JOSE and COSE existed).
- NIST's dates for deprecating and withdrawing quantum-vulnerable signatures (NIST IR 8547, initial public draft,
  proposed 2035 for withdrawal).
- The exact threshold Semgrep's `insufficient-ec-key-size` rule applies.

## Consequences

- Nothing changes in v1: the contract, the key ring, the realm and the compose secrets stay on ES256 and P-256.
- The algorithm stays pinned on both sides: the server signs only ES256, and the realm validates the signature from
  the JWKS URL (`deploy/keycloak/realm-baton.json`, `validateSignature`, `useJwksUrl`). A later change keeps it
  pinned on both sides and never takes the algorithm from the token's header.
- The Semgrep suppressions cite this record, those of `tools/compose_secrets.py` and of the e2e harness's
  `e2e/org_sign_in/conftest.py` included; a new P-256 key in a test needs the same `nosemgrep` with its reason.
- The move to ML-DSA is its own later task, opened when the three conditions hold; it changes `JsonWebKeySet` and
  `BrokerToken` in `contracts/openapi.yaml`, C-SSO-19, `tools/compose_secrets.py` and the realm.
- To revisit: at every Keycloak major update and yearly, the three conditions of decision 3.

## Plan of work

| Owner | Work | Contract |
| --- | --- | --- |
| Security engineer (The Keymaker) | Cite this record in the threat model's forged broker ID token row and its Semgrep rows, and add the accepted residual of a quantum forgery | — |
| QA engineer (Mouse) | Point the `insufficient-ec-key-size` suppressions of `e2e/org_sign_in/conftest.py` to this record | — |
| Software architect (The Architect) | Re-check the three conditions at each Keycloak major update and yearly | openapi.yaml (later) |
