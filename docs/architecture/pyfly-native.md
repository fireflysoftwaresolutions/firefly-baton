# pyfly in every layer of the server

How the baton server uses pyfly in every layer: the component model, one verified code pattern per layer, a
decision for every pyfly module, the hand-written pieces each module replaces, what stays as baton's own extension
on top of pyfly, the import rule, and the order in which the engineers move their code. Decision:
[ADR 0028](../adr/0028-pyfly-native-implementation.md) (D85). Version: pyfly **26.11.8** (git tag `v26.11.08`,
`uv.lock`); every path below is in `~/Development/fireflyframework/fireflyframework-pyfly` at that tag, and
`koinon/` is `~/Development/fireflyframework/firefly-koinon/backend/src/koinon`, a production pyfly application.

## Contents

- [Rules](#rules)
- [The component model](#the-component-model)
- [Domain](#domain)
- [Application](#application)
- [Persistence](#persistence)
- [Web](#web)
- [Security](#security)
- [Live stream, MCP, and jobs](#live-stream-mcp-and-jobs)
- [Configuration, startup, and observability](#configuration-startup-and-observability)
- [Tests](#tests)
- [Every pyfly module: adopt or not](#every-pyfly-module-adopt-or-not)
- [What replaces baton's hand-written code](#what-replaces-batons-hand-written-code)
- [What stays as baton's extension](#what-stays-as-batons-extension)
- [The needs of multipurpose work, time travel and resilience](#the-needs-of-multipurpose-work-time-travel-and-resilience)
- [The import rule](#the-import-rule)
- [Order of the move](#order-of-the-move)
- [Verification](#verification)
- [Changelog](#changelog)

## Rules

1. **A pyfly API exists for it: use it.** baton writes its own code only where pyfly has no API (listed in
   [What stays](#what-stays-as-batons-extension)), and then as a pyfly bean, a filter, a customizer, or a port
   adapter, never beside the framework.
2. **The contracts win over pyfly's defaults.** Where a pyfly default answers differently from
   `contracts/openapi.yaml` (problem `type` URIs, idempotency semantics, cursors), baton configures or extends pyfly
   to answer the contract; it never changes the contract to fit a default.
3. **The design rules stay.** Scope locks before row locks, database time for leases, one journal entry per change
   in the same transaction, text through `frame()`: pyfly is how they are written, not a reason to drop one.

## The component model

| Need | pyfly | Where it is used in baton |
| --- | --- | --- |
| Stereotypes | `@component`, `@service`, `@repository`, `@controller`, `@rest_controller`, `@controller_advice`, `@configuration` with `@bean` factories (`pyfly.container`) | `@service` for application services and handlers, `@repository` for every persistence adapter, `@rest_controller` for every web adapter, `@controller_advice` for the problem renderer, `@component` for filters, customizers and sinks, `@configuration` + `@bean` for third-party objects (the JWKS validator, the sink, the MCP server) |
| Scanning | `@pyfly_application(name=…, version=…, scan_packages=[…])` (`pyfly.core`) | `baton_server.app.BatonApplication` scans `baton_server` |
| Choosing a bean | `@primary`, `@order`, `Annotated[T, Qualifier("name")]`, `Provider[T]` for lazy or optional lookups, `@lazy` (`pyfly.container`) | `Qualifier` for the two datasources' sessions only if a second datasource appears (none in v1); `@order` on filters; `Provider[T]` where a bean is optional (the checkpoint sink when none is configured) |
| Conditions | `conditional_on_property`, `conditional_on_bean`, `conditional_on_missing_bean`, `conditional_on_class`, `conditional_on_expression`, `conditional_on_resource`, `conditional_on_single_candidate`, `conditional_on_web_application` (`pyfly.context`) | `conditional_on_property("baton.checkpoint-sink.kind", having_value="directory")` picks the sink; `conditional_on_property("baton.surfaces.mcp", …)` mounts `/mcp`; `conditional_on_missing_bean` for test doubles of the clock |
| Lifecycle | `@post_construct`, `@pre_destroy` (`pyfly.context`), `pyfly.kernel.SmartLifecycle` phases, application events `ApplicationReadyEvent`, `ContextClosedEvent` with `@app_event_listener` | The LISTEN connection of the live fan-out starts in `@post_construct` and closes in `@pre_destroy`; readiness turns red on `ContextClosedEvent` before the shutdown grace (R52.2) |
| Scopes | `Scope.SINGLETON` (default), `TRANSIENT`, `REQUEST`, `refresh_scope` | Singletons everywhere; request data is read from `RequestContext`, never from a request-scoped bean (a request-scoped customizer is refused, `docs/modules/data-relational.md` "After-Begin Customizers") |
| Typed configuration | `@config_properties("baton")` on a frozen dataclass or a pydantic model, `Config.from_file("pyfly.yaml", active_profiles=[…])`, profile overlays `pyfly-<profile>.yaml`, environment `PYFLY_…` (`pyfly.core`) | `BatonProperties` replaces `configuration.py`'s hand-written reader; the profile checks (HTTPS in `prod`, loopback origins in `dev` and `test`) become validators of the model |

## Domain

pyfly.domain and pyfly.kernel import only the standard library (checked: [Verification](#verification), claim 1),
so the domain uses them and stays framework-free.

```python
# baton_server/coordination/domain/claim.py
from dataclasses import dataclass

from pyfly.domain import AggregateRoot, BusinessRuleViolation, DomainEvent, Specification, ValueObject
from pyfly.kernel import ConflictException


@dataclass(frozen=True, slots=True)
class FencingToken(ValueObject):
    value: int


@dataclass(frozen=True)
class ClaimParked(DomainEvent):  # pyfly assigns event_id and occurred_at
    claim_id: str = ""
    for_member: str = ""


class Claim(AggregateRoot[str]):
    # Class-level annotations name the fields pyfly's Mapper reads and writes (Verification, claim 5).
    id: str
    state: str
    lease_class: str
    fencing_token: int | None

    def __init__(self, id: str, state: str, lease_class: str, fencing_token: int | None) -> None:
        super().__init__(id)
        self.state, self.lease_class, self.fencing_token = state, lease_class, fencing_token

    def park_for(self, member: str, token: FencingToken) -> None:
        if self.state != "granted":
            raise ConflictException("The claim is no longer held", code="claim-no-longer-held")
        self.lease_class, self.fencing_token = "parked", token.value
        self.raise_event(ClaimParked(claim_id=self.id, for_member=member))


class IsLive(Specification[Claim]):  # in-memory predicate; SQL predicates live in persistence
    def is_satisfied_by(self, claim: Claim) -> bool:
        return claim.state == "granted"
```

- **Aggregates** extend `AggregateRoot[TID]`, **entities** `Entity[TID]`, **value objects** `ValueObject` with
  `@dataclass(frozen=True, slots=True)`, **domain events** `DomainEvent` (frozen dataclasses), **in-memory rules**
  `Specification[T]`. Pure policies (overlap, compatibility, calibration) stay plain functions.
- **Errors** are `pyfly.kernel` exceptions whose `code` is the contract's problem slug and whose `context` holds
  the problem's extension members: `ConflictException("…", code="claim-conflict", context={"conflicts": […]})`,
  `ForbiddenException(code="recent-sign-in-required")`, `PreconditionFailedException(code="stale-version", context=
  {"current": …})`, `BusinessRuleViolation(rule="transition-not-allowed", …)`. baton's `shared.kernel.errors`
  hierarchy goes; the slug list stays in `baton_protocol.problems` (shared with the CLI and SDK).
- **Domain events** are raised with `raise_event` and published by pyfly when the unit commits
  (`docs/modules/domain.md` "AggregateRoot"); journal entries are not domain events: see
  [Persistence](#persistence).

## Application

```python
# baton_server/handoffs/application/accept.py
from dataclasses import dataclass

from pyfly.container import service
from pyfly.cqrs import Command, CommandHandler, command_handler
from pyfly.data import transactional
from pyfly.data.relational.sqlalchemy import Isolation
from pyfly.resilience import retry
from pyfly.security import pre_authorize

from baton_server.shared.persistence.retryable import RETRYABLE  # 40001, 40P01, 55P03 as pyfly exceptions


@dataclass(frozen=True)
class AcceptHandoff(Command["HandoffView"]):
    handoff_id: str
    session_id: str | None


@command_handler
@service
class AcceptHandoffHandler(CommandHandler[AcceptHandoff, "HandoffView"]):
    def __init__(self, handoffs: "HandoffRepository", claims: "ClaimScopes", journal: "JournalPort") -> None:
        self._handoffs, self._claims, self._journal = handoffs, claims, journal

    @retry(3, delay=0.01, backoff=4.0, jitter=0.5, exceptions=RETRYABLE)  # outside the unit (pyfly moves it there)
    @transactional(isolation=Isolation.READ_COMMITTED)
    @pre_authorize("isAuthenticated")
    async def do_handle(self, command: AcceptHandoff) -> "HandoffView":
        # claims.md P10: park key, scope locks, target, transfer or park, journal, before-commit live events
        ...
```

- **Services** are `@service` classes with constructor injection from type hints; no `Container.resolve` in code.
- **Commands and queries** are `Command[R]` and `Query[R]` dataclasses with `@command_handler` / `@query_handler`
  classes; controllers and MCP tools send them on the injected `CommandBus.send` and `QueryBus.query`, so REST,
  MCP and the hook endpoints run the same handler (R11.3).
- **Transactions** are `@transactional` on the handler (`READ COMMITTED`; reports `REPEATABLE READ, read_only=True`).
  The retry on `40001`, `40P01` and `55P03` is pyfly's `@retry` outside it, with the 10, 40, 160 ms backoff of
  [data-model.md](data-model.md#transactions-per-command).
- **Integration events** go through pyfly's `EventPublisher` with the PostgreSQL transactional outbox
  (`pyfly.eda.provider: postgres`): the event row is written in the command's unit and delivered at least once
  after it (R52.5, `docs/modules/events.md` "The transactional outbox"). In-process reactions between contexts are
  `@app_event_listener(phase=TransactionPhase.BEFORE_COMMIT)` (`pyfly.data.transaction.synchronization`) on the
  facts, so they stay in the same transaction.
- **Jobs** are `@scheduled` methods of `@service` beans: see [Live stream, MCP, and jobs](#live-stream-mcp-and-jobs).

## Persistence

```python
# baton_server/coordination/adapters/persistence/models.py
from datetime import datetime
from uuid import UUID

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import BigInteger, String
from sqlalchemy.orm import Mapped, mapped_column


class ClaimModel(Base):
    __tablename__ = "claims"
    __table_args__ = {"schema": "baton"}
    org_id: Mapped[UUID] = mapped_column(primary_key=True)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    state: Mapped[str] = mapped_column(String(12))
    lease_class: Mapped[str] = mapped_column(String(8))
    fencing_token: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    lease_end: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
```

```python
# baton_server/coordination/adapters/persistence/claims.py
from uuid import UUID

from pyfly.container import repository
from pyfly.data import KeysetPosition, Mapper, Sort, Window
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import select, text

from baton_server.coordination.domain.claim import Claim

_mapper = Mapper()
_mapper.register_projection(Claim, ClaimModel, transforms={"id": lambda claim: claim.id})


@repository
class ClaimRepository(Repository[ClaimModel, tuple[UUID, UUID]]):
    async def find_parked_for(self, org: UUID, member: UUID, project: UUID) -> list[Claim]:  # read unit
        rows = await self._require_session().scalars(
            select(ClaimModel).where(
                ClaimModel.org_id == org,
                ClaimModel.holder_member_id == member,
                ClaimModel.project_id == project,
                ClaimModel.state == "granted",
                ClaimModel.lease_class == "parked",
            )
        )
        return [_mapper.map(row, Claim) for row in rows]

    async def lock_scopes(self, keys: list[int]) -> None:  # pyfly has no advisory-lock API
        for key in sorted(keys):
            await self._require_session().execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})

    async def save_claim(self, claim: Claim) -> None:
        await self.save(_mapper.project(claim, ClaimModel))

    async def scroll_project(self, project: UUID, after: KeysetPosition | None, size: int) -> Window[ClaimModel]:
        live_in_project = ProjectClaims(project)  # a pyfly.data Specification of this module
        return await self.scroll(Sort.by("granted_at"), after, size=size, spec=live_in_project)  # the cursor
```

- **Entity models** extend `pyfly.data.relational.sqlalchemy.Base` with `UtcDateTime` for every `timestamptz`;
  Alembic stays the migration tool (`uv run alembic upgrade head`; the server takes no `cli` extra of pyfly, so
  there is no `pyfly db`, D57); `ddl-auto` is `none`.
- **Repositories** are `@repository` classes extending `Repository[Model, ID]` (managed mode: the session comes
  from the unit per call). Derived queries (`find_by_org_id_and_human_id`) and `@query` replace hand-written
  `select`s where they express the query; `pyfly.data.Specification` builds the list filters.
- **Mapper** between entity models and aggregates: `Mapper.map(model, Aggregate)` builds the aggregate (its
  fields declared as class annotations), `Mapper.project(aggregate, Model)` with a registered projection writes it
  back (the `id` property is not in the aggregate's `vars`, so the projection names it; claim 5).
- **Pages**: `Pageable` and `Page` for offset pages the console needs; `scroll` with `Sort` and `KeysetPosition`
  for every API list. The contract's opaque `cursor` is a base64url of `KeysetPosition.keys` signed with the
  server's cursor key; `next_cursor` comes from `Window.next_position`.
- **The tenant setting** `baton.org_id` (and the other `SET LOCAL` values of a command) is an
  `AfterBeginCustomizer` bean that reads the principal from `RequestContext` and runs
  `SELECT set_config('baton.org_id', :org, true)` right after `BEGIN` in every unit, auto units included
  (`docs/modules/data-relational.md` "After-Begin Customizers"). Read auto units then run in a transaction, as RLS
  needs.
- **Raw SQL only where pyfly has no API**: `pg_advisory_xact_lock`, the definer functions
  (`baton_search_documents`, `baton_resolve_token`, …), `clock_timestamp()`, `nextval('fencing_token_seq')` and
  `NOTIFY`, always through the repository's `self._require_session()`, so they join the unit.
- **Row locks** use `find_by_id(id, lock=LockMode.PESSIMISTIC_WRITE)` (koinon `sharing/service.py`) or
  `select(...).with_for_update(skip_locked=True)` for the sweeper.

## Web

```python
# baton_server/handoffs/adapters/web/controller.py
from pyfly.container import rest_controller
from pyfly.cqrs import CommandBus
from pyfly.web import Body, Header, PathVar, Valid, post_mapping, request_mapping

from baton_server.handoffs.adapters.web.models import HandoffAcceptBody, HandoffBody


@rest_controller
@request_mapping("/v1/handoffs")
class HandoffController:
    def __init__(self, commands: CommandBus) -> None:
        self._commands = commands

    @post_mapping("/{handoff_id}:accept")
    async def accept(
        self, handoff_id: PathVar[str], body: Valid[Body[HandoffAcceptBody]], idempotency_key: Header[str | None] = None
    ) -> HandoffBody:
        return HandoffBody.of(await self._commands.send(AcceptHandoff(handoff_id, body.session)))
```

```python
# baton_server/shared/web/problems.py
from pyfly.container import controller_advice
from pyfly.kernel import PyFlyException
from pyfly.web import exception_handler
from starlette.responses import JSONResponse


@controller_advice
class ProblemAdvice:
    @exception_handler(PyFlyException)
    async def problem(self, exc: PyFlyException, request) -> JSONResponse:
        # status from pyfly's mapping; type https://baton.firefly.dev/problems/<exc.code>; exc.context members
        ...
```

- **Controllers** are `@rest_controller` with `@request_mapping` and `@get_mapping`, `@post_mapping`,
  `@put_mapping`, `@patch_mapping`, `@delete_mapping`; parameters are `PathVar[T]`, `QueryParam[T]`, `Header[T]`,
  `Cookie[T]`, `Valid[Body[T]]` with pydantic models generated to match `contracts/openapi.yaml`.
- **Errors**: one `@controller_advice` renders every `PyFlyException` as the contract's RFC 9457 problem
  (`application/problem+json`, `type` from the slug, extension members from `context`). pyfly's own problem mode
  (`pyfly.web.problem-details.enabled`) writes `type: about:blank` (`src/pyfly/web/adapters/starlette/errors.py`),
  so it stays off; validation errors (`Valid`) are converted to `validation` with `errors[]` in the same advice.
- **Filters** are `OncePerRequestFilter` beans ordered with `@order`: pyfly's `TransactionIdFilter` and
  `CorrelationFilter` (request id, `traceparent`), `SecurityHeadersFilter`, `RequestLoggingFilter`,
  `MetricsFilter`, `TracingFilter`; baton's own `BatonAuthenticationFilter`, `RateLimitFilter` and
  `ConsoleCsrfFilter` ([Security](#security)). pyfly's `CsrfFilter` checks the fixed `X-XSRF-TOKEN` header
  against the `XSRF-TOKEN` cookie (`src/pyfly/security/csrf.py`), while the contract names `X-Baton-CSRF` and
  `__Host-baton_csrf`, so the console's check is baton's filter; pyfly's `IdempotencyWebFilter` is not used
  either ([module table](#every-pyfly-module-adopt-or-not)).
- **OpenAPI**: the served document is `contracts/openapi.yaml`, not one generated from the controllers
  (`docs_enabled=False`); the contract test compares the routes pyfly registered with the document's operations.

## Security

- **Authentication** is a `BatonAuthenticationFilter(OncePerRequestFilter)` bean, as koinon's `ApiBearerFilter`
  (`koinon/security/oidc.py`): it resolves `Authorization: Bearer btn_…` through the token service (or the console
  cookie through the console session service), builds a `pyfly.security.SecurityContext` with baton's principal in
  `attributes`, sets `request.state.security_context` and `RequestContext.current().security_context`, and runs the
  rest of the chain inside `SecurityContextHolder.using(context)`. `/mcp` uses pyfly's
  `OAuth2ResourceServerFilter` with the bounded `JWKSTokenValidator` against Keycloak (D37), plus the connector
  header tokens through the same token service.
- **Authorization** per operation: `@pre_authorize` on handlers with a `PermissionEvaluator` bean that answers
  baton's role, project role and scope rules (`hasPermission(#command.project, 'policy:write')`); `HttpSecurity`
  only for the coarse URL rules (`/actuator/**` internal, `/v1/meta` public). The `x-baton-authorization` of every
  operation is checked against the evaluator by the contract test.
- **Step-up** is a `PermissionEvaluator` rule: the `admin` scope exists only when the console session's `auth_time`
  is under 15 minutes old or the token is an admin token; otherwise `ForbiddenException(code=
  "recent-sign-in-required")`.
- **Rate limits**: pyfly's `RateLimiter` token bucket per key (principal, IP for the device flow), held in a bounded
  map by `RateLimitFilter`; `RateLimitException` renders as 429 `rate-limited` with `Retry-After` from the bucket.

## Live stream, MCP, and jobs

- **Live stream**: `@sse_mapping("/v1/stream")` on a `@rest_controller`; the handler is an async generator whose
  parameters resolve as in any controller (`ParameterResolver`, `src/pyfly/web/sse/adapters/starlette.py`), so it
  takes `Header[str | None]` for `Last-Event-ID` and `QueryParam` for `project` and `types`. It yields
  `format_sse_event(data, event=type, id=live_id)` strings and `: keep-alive` comments; the per-event visibility
  filter stays baton's. Each of the replica's two LISTEN connections, the live fan-out's and the lesson cache's
  (`LessonChangeListener`), is a `@component` with `@post_construct` and `@pre_destroy`.
- **MCP**: `pyfly.mcp.McpServer` with `@server.tool(annotations=…, structured_output=True)` per tool of
  `contracts/mcp-tools.json` (koinon `mcp/catalog_tools.py`), mounted with `McpTransport` and its sessions in
  `SqlMcpSessionStore`; each tool sends the same command or query as its REST operation.
- **Jobs**: `@scheduled(fixed_delay=timedelta(seconds=1))` with no lock for the sweeper (every replica sweeps, with
  `SKIP LOCKED`, claims.md P7); `@scheduled(cron=…, lock="baton.retention", lock_ttl=…)` with pyfly's
  `PostgresAdvisoryLock` for the once-a-day jobs (retention, partitions, checkpoints), so one replica runs each.

## Configuration, startup, and observability

- `pyfly.yaml` with `pyfly-dev.yaml`, `pyfly-test.yaml`, `pyfly-prod.yaml`; `baton.*` keys bound by
  `@config_properties("baton")`; every key from the environment as `PYFLY_…` (12-factor).
- `baton_server.app`: `@pyfly_application(name="firefly baton", version=…, scan_packages=["baton_server"])`, the ASGI
  app from `pyfly.web.adapters.fastapi.app.create_app(…, docs_enabled=False, actuator_enabled=True)` (koinon
  `app.py`), started by `pyfly.server.launch("baton_server.main:app", …)` in `baton-server`.
- **Logging**: `pyfly.logging.get_logger` everywhere; redaction by `pyfly.logging.redaction.*` with
  `extra-patterns` for baton tokens (`btn_[a-z]{3}_[0-9A-Za-z]{43}_[0-9A-Za-z]{6}`), `deny-fields` for
  `authorization`, `x-baton-access-reason` and `cookie`, and `preserve-patterns` for TypeIDs.
- **Metrics and traces**: `@timed` and `@counted` (`pyfly.observability.metrics`), `@span` (`pyfly.observability`) with the
  Prometheus export and OpenTelemetry tracing; the budgets of R53 read these metrics.
- **Health**: actuator `/actuator/health/liveness` and `/readiness` with a `HealthIndicator` bean for PostgreSQL
  and one for the live stream's LISTEN connection (the lesson cache's own LISTEN connection is not in readiness:
  data-model.md, "LISTEN and NOTIFY"); readiness fails while PostgreSQL is unreachable (R52.1) and from
  `ContextClosedEvent` (R52.2).

## Tests

- Unit tests of the domain need no container. Service tests use `service_slice` or `create_test_container()` with
  `mock_bean()` only for ports to outside systems (the identity provider, the sink); `assert_event_published` for
  integration events.
- Persistence and web tests use `postgres_container()` (Testcontainers PostgreSQL 17) with `data_slice` and
  `web_slice`, `PyFlyTestClient` for HTTP, and `StatementCounter` for the N+1 and hot-query budgets (R53.3); never
  SQLite.
- The contract test validates answers recorded through `PyFlyTestClient` against `contracts/openapi.yaml`.

## Every pyfly module: adopt or not

Every package under `src/pyfly` at 26.11.8, with its guide under `docs/modules/` (`docs/audit*.md` for audit).

| pyfly module | baton need | Decision |
| --- | --- | --- |
| `container`, `context`, `core`, `config` | Component model, lifecycle, typed configuration | **Adopt**: [The component model](#the-component-model) |
| `kernel` | Exceptions, lifecycle phases | **Adopt**: the domain's errors |
| `domain` | Aggregates, entities, value objects, domain events, specifications | **Adopt**: [Domain](#domain) |
| `data` (`relational` SQLAlchemy) | Repositories, mapping, pages, keyset cursors, transactions, customizers | **Adopt**: [Persistence](#persistence) |
| `data` (document, MongoDB) | — | **Not adopted**: PostgreSQL is the only store (ADR 0002) |
| `transactional` (sagas, workflows, TCC) | — | **Not adopted**: every command is one local transaction; nothing spans services |
| `cqrs` | Commands and queries shared by REST, MCP, and hooks | **Adopt**: [Application](#application) |
| `eda` and the outbox | Integration events delivered at least once (R52.5), webhooks later | **Adopt**: `postgres` provider with the transactional outbox; in-process facts as application events |
| `eventsourcing` | Time travel (R51, D80) | **Not adopted**: D80 keeps state tables with history tables written by triggers; event-sourced aggregates would replace the state tables and the journal's role as proof. Its `ProjectionRunner` is not needed either: history rows are written in the same transaction |
| `messaging` (Kafka, RabbitMQ) | — | **Not adopted**: no broker in v1; the outbox and LISTEN/NOTIFY suffice |
| `web` (controllers, params, validation, filters, SSE) | REST API, console BFF, live stream | **Adopt**: [Web](#web), [Live stream](#live-stream-mcp-and-jobs) |
| `web` `IdempotencyWebFilter` | Idempotency keys | **Not adopted**: it caches the response after the handler, keyed by method, path and key only (`src/pyfly/web/adapters/starlette/filters/idempotency_filter.py`): no principal scope, no body check (422 `idempotency-key-reuse`), stores token secrets, and is not in the command's transaction, so R52.3's exactly one effect fails across replicas. baton's idempotency store stays, as a `@repository` written in the handler's unit |
| `validation` | Request validation | **Adopt** `Valid[…]` and pydantic constraints; its financial validators (IBAN, BIC) have no use |
| `security` | Authentication, method security, CSRF, headers, password encoding | **Adopt** `SecurityContext`, `SecurityContextHolder`, `@pre_authorize`, `PermissionEvaluator`, `HttpSecurity`, `SecurityHeadersFilter`; `CsrfFilter` is not used (fixed header and cookie names that differ from the contract's); passwords, form login, HTTP Basic, X.509 and switch-user have no use (no passwords in baton) |
| `oauth2` | Console sign-in (OIDC code with PKCE), resource server for `/mcp`, device flow | **Adopt** `OAuth2Client`, `generate_pkce` and the resource server's bounded JWKS validator against Keycloak (D37); the device flow's server side (RFC 8628 endpoints) stays baton's: pyfly's `DeviceAuthorization` is the client side |
| `idp` | Identity provider | **Not adopted**: Keycloak is the identity provider (D37); `KeycloakIdpAdapter` administers users, which baton never does |
| `session` | The console's server session | **Not adopted**: the console session is a database row with `auth_time`, idle and absolute ends and revocation by NOTIFY (data-model.md `console_sessions`); pyfly's stores are in-memory or Redis |
| `resilience` | Timeouts, retries, circuit breakers, rate limits (R52.4) | **Adopt** `@retry` for retryable SQL states, `RateLimiter` for request limits, `CircuitBreaker`, `time_limiter` and `bulkhead` on every outbound call |
| `client` | Outbound HTTP: the identity provider, the checkpoint sink, telemetry export, the pull request check's GitHub calls (in the action, not the server) | **Adopt** `@http_client` / `@service_client` with `RetryPolicy` and `CircuitBreaker` for every outbound call of the server |
| `cache` | Exact invalidation (R53.4) | **Adopt** `@cacheable` and `@cache_evict` over `TransactionAwareCache` (evictions after commit) for the lesson cache, invalidated by NOTIFY (no replica caches project policies, D821); never for claim state, which is always read from PostgreSQL (NFR-7) |
| `feature_flags` | Surface switches (R38.13) | **Not adopted**: a surface switch is an organization setting with a reason, journaled and enforced per call, not a targeted rollout flag; OpenFeature and flagd would add a second source of truth |
| `ecm` | Documents of R42 to R44 | **Not adopted**: baton stores addresses, versions and hashes, never document contents (R42.3, R44.1) |
| `audit` | The journal and its external checkpoints | **Journal: not adopted**: the hash chain, canonical content, per-organization chains and verification are published contracts (ADR 0004, events.md); a second audit journal would split the proof. **Checkpoint sink: adopted**: the `ArchiveSink` port and `LocalArchiveAdapter` (content-addressed, no overwrite, fsync before acknowledgement, `docs/audit-archive.md`) replace the hand-written directory sink on POSIX hosts; an object-lock sink implements the same port |
| `webhooks` (inbound) | — | **Not adopted** in v1: baton receives no webhooks (the pull request check calls baton) |
| `callbacks` (outbound webhooks) | Webhooks of the next release (R19) | **Adopt when R19 ships**: subscriptions, HMAC signing and retries fed by the outbox; not built in v1 |
| `notifications` | Email for the inbox | **Not adopted** in v1: the inbox is in-app (R37.5); email digests are not in v1 |
| `i18n` | Translated messages | **Not adopted** in v1: answers and problems are American English; the console localizes its own copy |
| `plugins` | Organization-defined kinds (R48) | **Not adopted**: organization kinds are data (rows with validation), not code loaded into the server |
| `rule_engine` | Policies, playbook transitions | **Not adopted**: the policy is a typed document read by the claim and item procedures; a rule DSL would make claims.md's procedures non-normative |
| `aop` | Cross-cutting logging, metrics, audit | **Adopt** for metrics and logging around handlers (`@around` on `@command_handler` classes); never for the journal, which is an explicit step of each command |
| `scheduling` | Sweeper, daily jobs | **Adopt**: `@scheduled`, `PostgresAdvisoryLock` |
| `mcp` | `/mcp` | **Adopt**: `McpServer`, `McpTransport`, `SqlMcpSessionStore` |
| `websocket` | — | **Not adopted**: the live stream is SSE (ADR 0007) |
| `actuator` | Health, readiness, metrics | **Adopt**, internal port only |
| `observability`, `logging` | Metrics, traces, correlation, redaction | **Adopt**: [Observability](#configuration-startup-and-observability) |
| `server` | Granian, Uvicorn, or Hypercorn | **Adopt** `launch` with Uvicorn (portable to the macOS and Windows CI of ADR 0022; no uvloop requirement) |
| `starters` | Bundles | **Not adopted**: `enable_domain_stack` activates sagas, event sourcing and the rule engine baton does not use; the beans baton needs are scanned explicitly |
| `admin` | Admin dashboard | **Not adopted**: it exposes beans, configuration and loggers; the console is baton's only UI and the actuator stays internal |
| `shell` | Commands | **Not adopted**: the CLI is a separate Python 3.11 package (ADR 0002); server maintenance runs as scheduled jobs and Alembic |
| `config_server` | Central configuration | **Not adopted**: one deployment, environment configuration (12-factor) |
| `agentic` | AI agents inside the server | **Not adopted** in v1: baton coordinates agents, it runs none; the AI features of the next release decide again |
| `testing` | Containers, slices, clients | **Adopt**: [Tests](#tests) |

## What replaces baton's hand-written code

| Hand-written today | Replaced by | Owner |
| --- | --- | --- |
| `shared/web/problems.py` (problem handlers) | One `@controller_advice` with `@exception_handler(PyFlyException)` rendering the contract's problems | Backend engineer |
| `shared/web/context.py` (request id, principal, client address) | `RequestContext`, `TransactionIdFilter`, `CorrelationFilter`, `SecurityContextHolder`; the trusted-proxy client address stays a small helper | Backend engineer |
| `shared/web/commands.py` (idempotent command runner) | Controllers sending on `CommandBus`; the idempotency gate becomes a `@repository` used inside each command's `@transactional` unit | Backend engineer |
| `shared/web/security.py` `AuthenticationMiddleware` | `BatonAuthenticationFilter(OncePerRequestFilter)` setting pyfly's `SecurityContext` | Backend engineer |
| `shared/web/security.py` `SecurityHeadersMiddleware` | pyfly `SecurityHeadersFilter` configured with the overview's headers | Backend engineer |
| `shared/web/security.py` `TokenBucketLimiter` | pyfly `RateLimiter` per key in `RateLimitFilter` | Backend engineer |
| `shared/web/security.py` `redact`, `RedactingFilter`, `install_redaction` | `pyfly.logging.redaction.*` with baton's patterns | Backend engineer |
| `shared/kernel/errors.py` (`DomainError` and subclasses) | `pyfly.kernel` exceptions with `code` = problem slug | Backend engineer, then every context owner |
| `shared/kernel/pagination.py` (`Cursor`, `PageRequest`, `Page`) | `Pageable`, `Page`, `Window`, `KeysetPosition`; the cursor codec stays (signed base64url of the position) | Database engineer |
| `shared/kernel/events.py` `DomainEvent` | `pyfly.domain.DomainEvent`; `ChainRef`, `TextField` and `PathMention` stay: they describe journal entries | Backend engineer |
| `shared/kernel/transactions.py` and `shared/persistence/unit_of_work.py` | Replaced: `PostgresUnitOfWork` and the kernel's `UnitOfWork` protocol are gone, and every command runs on `@transactional`, `@retry` and `TransactionTemplate` where code needs a block; the kernel module keeps `TransactionSettings`, `bind_transaction_settings` and `current_transaction_settings`, which the tenant customizer reads; the before-commit ordering of the live writer stays as one `TransactionSynchronization` | Database engineer |
| `shared/persistence/settings.py` (`SET LOCAL baton.*`) | An `AfterBeginCustomizer` bean | Database engineer |
| `shared/persistence/session.py` (ambient session) | The repository's `self._require_session()` | Database engineer |
| `shared/persistence/retry.py` | pyfly `@retry` with baton's retryable SQL states | Database engineer |
| `shared/persistence/maintenance.py` | `@scheduled(cron=…, lock=…)` jobs calling the definer functions | Database engineer |
| `integration/rest/contract.py` (authorization from the OpenAPI document) | `@pre_authorize` and the `PermissionEvaluator`; the document is read only by the contract test that checks they agree | Backend engineer |
| `integration/live/stream.py` | `@sse_mapping` endpoint and a `@component` LISTEN fan-out with `@post_construct` and `@pre_destroy` | Backend engineer |
| `integration/hooks/service.py` | `@command_handler` classes (`PostSessionEvent`, `ReplaySession`, `PostGitEvent`) behind a `@rest_controller`; `answers.py` (fixed templates through `frame()`) stays | Backend engineer |
| `journal/adapters/sink/directory.py` | pyfly `ArchiveSink` with `LocalArchiveAdapter`, chosen with `conditional_on_property` | Backend engineer |
| `configuration.py` | `@config_properties("baton")` model with validators, `pyfly.yaml` and its profiles | Backend engineer |

## What stays as baton's extension

These have no pyfly API; each lives in `shared` as a pyfly bean or a plain module:

- **Identifiers**: UUIDv7 keys and TypeIDs at the edge (`shared/kernel/ids.py`, ADR 0020).
- **Attribution and principal**: `shared/kernel/attribution.py`, `principal.py`, carried in `SecurityContext.attributes`.
- **Text that reaches agents**: `shared/kernel/text.py`, `frame()` and `sanitize_inline()` (ADR 0026).
- **The database clock**: `shared/kernel/clock.py` (`clock_timestamp()` after the scope locks, claims.md).
- **Advisory locks and the lock order**: `shared/persistence/locks.py` (scope keys, park keys) inside the unit's
  session.
- **The journal**: append, hash chain, checkpoints, verification (ADR 0004), and the live event writer as the
  last `before_commit` step.
- **Idempotency store**: a `@repository` written in the handler's unit (the module table says why).
- **NOTIFY channels**: `shared/persistence/notify.py`, four fixed channels (data-model.md, "LISTEN and NOTIFY").
- **Problem slugs**: `baton_protocol.problems`, shared with the clients.
- **The console's CSRF check**: `ConsoleCsrfFilter(OncePerRequestFilter)` on the contract's header and cookie names.
- **One organization per open unit**: `bind_transaction_settings` refuses settings for another organization or caller
  while a unit is open (D826), through the check `shared.persistence.settings` registers in the kernel with
  `check_bindings_with` (the kernel may not import `pyfly.data`); the tenant customizer keeps each unit's settings on
  it as `UnitSettings`, a `TransactionSynchronization` it returns from `after_begin`. pyfly's `@transactional` joins
  a nested boundary without `BEGIN` and has no such check; the same organization and caller with another request id
  still joins.
- **Scheduled job runs**: `shared/observability/jobs.py`, `ScheduledJobRuns`, a pyfly `BeanPostProcessor` that
  wraps each `@scheduled` method after `@post_construct`, keeping its pyfly attributes, so the scheduler and
  `baton-server job run` record every run's last success and last failure (ADR 0037, NFR-14); the
  `BatonScheduledJobStale` alert reads them.
- **The event bus check in readiness only**: `shared/web/health.py`, `EventBusInReadiness`, a pyfly
  `BeanPostProcessor` that replaces pyfly's `eda_health` bean with `EventBusReadiness` before the actuator registers
  it. pyfly's check declares no probe group, so it would also run in liveness, and a database that stops answering
  would fail liveness on every replica at once (ADR 0037 decision 1). The wrapper puts it in readiness only and bounds
  its answer to 0.25 seconds, `UNKNOWN` past that, so readiness answers within 3 seconds while PostgreSQL does not.
- **Every request traced**: `shared/observability/tracing.py`, `TraceEveryRequest`, a pyfly `BeanPostProcessor`
  that gives the tracer provider pyfly builds the always-on sampler. pyfly builds it without a sampler, so the SDK
  would take `OTEL_TRACES_SAMPLER` or follow the caller's `traceparent`, and a caller that sends its sampled flag off
  would leave no server span; a sampler the environment names is not applied, and the start warns once.
- **Request ids in log lines**: `shared/observability/log_context.py`, two `OncePerRequestFilter`s. pyfly's logging
  adds the active span's ids and structlog's context variables only; `RequestLogContextFilter` binds the correlation
  id (a plain token only) and sets it on the server span, and `CallerLogContextFilter` binds, after sign-in, the
  member id the caller acts as and, for a service account, its id too, so a delegated program's lines carry both.
  `RequestLogContextFilter` clears what both bound once the access log line is written; names, emails and tokens
  never reach a log line (AC-148).

## The needs of multipurpose work, time travel and resilience

What serves each need of R41 to R53 (ADRs 0031 to 0041), with the layer it lives in:

| Need | pyfly serves it with | baton's own part |
| --- | --- | --- |
| `baton.txn` per transaction (ADR 0036) | the `AfterBeginCustomizer` bean that already sets `baton.org_id`, `baton.member_id` and `baton.request_id` | a UUIDv7 per unit of work, set with them |
| The journal position as the last step | `TransactionSynchronization.before_commit`, the hook the live writer already uses | `PositionPort.commit_position()` calls `baton_commit_position()`, then the live writer runs |
| `as_of` reads | `@transactional(read_only=True, isolation=REPEATABLE_READ)` on `@query_handler` classes; `Pageable`, `Window` and `KeysetPosition` with the declared sort keys | `shared.persistence.AsOfReader`: the current-plus-history union per tracked table, the 30-second window, the position headers |
| History tables and their triggers | Alembic (pyfly's migration environment) | the `baton_track_history()` helper in the migrations |
| Validation against registry versions (R48.2) | none: pyfly `validation` is pydantic for request models | the `registry` context validates with `jsonschema` 4.26 (Draft 2020-12, already locked in the workspace's `contracts` group; the Backend engineer adds it to the server's dependencies) and the safety rules of ADR 0033 |
| Compiled validators per reference | `@cacheable` over the in-memory cache (immutable keys, never evicted) | — |
| Policy and lesson caches with exact invalidation (R53.4) | `@cacheable`, `@cache_evict` over `TransactionAwareCache`, evicted after commit | `NOTIFY baton_cache` for the other replicas; entries stamped with their journal position, bypassed below `Baton-Min-Position` |
| Outbound calls (R52.4) | `@http_client` with `RetryPolicy`, `CircuitBreaker`, `bulkhead`, `time_limiter` | the breaker metric `baton_breaker_open{dependency}` |
| Integration events (R52.5) | `eda` with the PostgreSQL transactional outbox and its relay | the CloudEvents mapping of journal entries (ADR 0013), event id = entry id |
| Health, readiness, graceful shutdown (R52.1, R52.2) | `actuator` health and readiness indicators; `@pre_destroy` lifecycle order; `launch` with Uvicorn's graceful timeout | readiness rules of ADR 0037 (database, LISTEN connection, migrations, draining) |
| Retries of serialization failures | `@retry` with baton's retryable SQL states | a new transaction with the same idempotency key |
| Sweeps and nightly jobs | `@scheduled` with `PostgresAdvisoryLock` | connector claim lapse, history partitions ahead, nightly `verifyState`, retention of history and positions |
| The journal position in MCP answers | the MCP SDK's `CallToolResult` with `_meta`, which pyfly's `McpServer._native_call` passes through (`src/pyfly/mcp/server.py`) | the tool adapter adds `io.firefly.baton/journal_position` |
| Part and partition overlap, the playbook gate | none (pure rules) | `coordination.domain` and `execution.domain`, on `pyfly.domain` value objects; no `rule_engine` |
| State verification (R50.8) | `@query_handler` on the read-only role | `journal.application` `StateFold` |
| `baton watch` | none: a client in the CLI package (Python 3.11+, no pyfly) | `baton_cli.watch` on `watchfiles` (ADR 0039) |

`eventsourcing` stays unadopted (D80): history rows are written by triggers in the same transaction, and the journal
remains the proof.

## The import rule

Rule 2 of [layout.md](layout.md#dependency-rules) changes from "the domain imports no framework" to: **the domain
may import `pyfly.domain` and `pyfly.kernel`, nothing else of pyfly**, plus the standard library,
`baton_server.shared.kernel` and `baton_protocol`. In `pyproject.toml` (Release engineer):

```toml
[[tool.importlinter.contracts]]
id = "domain-imports"
name = "2. The domain imports only the standard library, pyfly.domain, pyfly.kernel, the shared kernel and baton_protocol"
type = "allowed_imports"
source_modules = ["baton_server.*.domain"]
allowed_modules = ["pyfly.domain", "pyfly.kernel", "baton_server.shared.kernel", "baton_protocol"]
```

Rule 4 (the shared kernel) gets the same two pyfly packages. Rules 1, 3, 5 to 9 are unchanged; rule 9 (SQL only in
persistence) now also covers raw `text()` in repositories.

## Order of the move

Each step leaves the suite green and is one pull request; the steps of one line run in sequence, lines B and C in
parallel once A is merged.

| Step | Who | What | Done when |
| --- | --- | --- | --- |
| A1 | Release engineer | The import-linter change; `pyfly.yaml` and its profiles | `uv run lint-imports` passes with the new rule |
| A2 | Backend engineer | `app.py` on `@pyfly_application`, `create_app`, `launch`; `BatonProperties`; the problem advice; the filters (authentication, rate limit, security headers, CSRF, correlation); log redaction | The existing web tests pass through `PyFlyTestClient` |
| A3 | Database engineer | `AfterBeginCustomizer` for `baton.*`, `@transactional` and `@retry`, the shared `Base`, the cursor codec on `KeysetPosition` | The integration tests pass on Testcontainers with RLS on |
| B1 | Database engineer | Entity models and `@repository` classes for identity, portfolio, and coordination | Each port's integration tests pass against the repository |
| B2 | Backend engineer | identity, coordination, execution and handoffs on `pyfly.domain` aggregates and CQRS handlers; the hook endpoints as handlers; the live stream on `@sse_mapping`; the sink on `ArchiveSink` | Unit, property and integration suites green; the stateful claim test green |
| C1 | Database engineer | Entity models and repositories for work, ledger, inbox, and knowledge | Same |
| C2 | Senior engineer | work, ledger, inbox, and knowledge on aggregates and handlers; search through the repository's definer call | Same |
| D | Backend engineer | MCP on `McpServer` sending the same commands and queries | MCP equals REST in the MCP suite |
| E | QA engineer | The old modules of [What replaces](#what-replaces-batons-hand-written-code) are deleted; a test fails if one is imported | `rg` finds none of them |

## Verification

Checked on 2026-12-21 against pyfly 26.11.8 installed in this workspace (`uv run --package firefly-baton-server`),
with a spike in the architect's scratch folder:

| # | Claim | Source | Kind |
| --- | --- | --- | --- |
| 1 | Importing `pyfly.domain` and `pyfly.kernel` loads no module outside the standard library and pyfly | spike, `sys.modules` before and after; `src/pyfly/domain/*.py`, `src/pyfly/kernel/*.py` | primary |
| 2 | Every symbol named on this page exists at 26.11.8 (`pyfly.container`, `pyfly.context`, `pyfly.core`, `pyfly.data`, `pyfly.cqrs`, `pyfly.eda`, `pyfly.scheduling`, `pyfly.web`, `pyfly.web.sse`, `pyfly.security`, `pyfly.mcp`, `pyfly.resilience`, `pyfly.client`, `pyfly.cache`, `pyfly.actuator`, `pyfly.observability`, `pyfly.logging`, `pyfly.testing`) | spike, `hasattr` on each | primary |
| 3 | `Mapper.map` builds a frozen dataclass from an entity model and an entity model from a dataclass | spike | primary |
| 4 | `Mapper.map` cannot build an `AggregateRoot` subclass that declares no annotations (`TypeError`, no fields found) | spike; `src/pyfly/data/mapper.py` `_get_field_names` | primary |
| 5 | With its fields as class annotations, `Mapper.map(model, Aggregate)` builds it; mapping back loses `id` (not in `vars`), and `register_projection(…, transforms={"id": …})` with `project` writes it | spike | primary |
| 6 | `KeysetPosition.of(**keys)` is a value (equal positions compare equal) | spike; `docs/modules/data-relational.md` "Slices and keyset scrolling" | primary |
| 7 | pyfly's problem mode writes `type: about:blank` | `src/pyfly/web/adapters/starlette/errors.py` `global_exception_handler` | primary |
| 8 | `IdempotencyWebFilter` keys on method, path and key and caches after the handler | `src/pyfly/web/adapters/starlette/filters/idempotency_filter.py` | primary |
| 9 | `RateLimiter` is one in-process token bucket per instance | `src/pyfly/resilience/rate_limiter.py` | primary |
| 10 | `AfterBeginCustomizer` runs after `BEGIN` in every unit, auto units included, and makes read units transactional | `docs/modules/data-relational.md` "After-Begin Customizers" | primary |
| 11 | `@retry` belongs outside `@transactional`, and pyfly moves it there when written the other way | `src/pyfly/resilience/retry.py` docstring | primary |
| 12 | SSE handlers resolve their parameters like controller methods | `src/pyfly/web/sse/adapters/starlette.py` (`ParameterResolver`) | primary |
| 13 | `@scheduled(lock=…, lock_ttl=…)` with `PostgresAdvisoryLock` runs one instance of a job | `src/pyfly/scheduling/decorators.py`, `adapters/postgres_lock.py` | primary |
| 14 | pyfly's `CsrfFilter` uses the fixed `X-XSRF-TOKEN` header; a `Header[T]` parameter binds the header named like the parameter with `_` as `-` | `src/pyfly/security/csrf.py`, `src/pyfly/web/adapters/starlette/resolver.py` | primary |
| 15 | `LocalArchiveAdapter` writes content-addressed objects without overwrite and fsyncs before acknowledging; pyfly presents it as its local adapter | `docs/audit-archive.md` | primary |

Could not verify in the spike: the `PermissionEvaluator` expression with a command argument
(`hasPermission(#command.project, …)`), and `@pre_authorize` on a `do_handle` that `@transactional` also wraps.
Step A2 starts with a test of both; if either fails, the authorization check moves to the first statement of the
handler and the table above is corrected.

## Changelog

### 2026-12-25: every request traced

- **Added:** the `TraceEveryRequest` post-processor among [baton's extensions](#what-stays-as-batons-extension).

### 2026-12-25: request ids in log lines

- **Added:** the two log context filters among [baton's extensions](#what-stays-as-batons-extension); a delegated
  program's lines carry its member id and its service account id.

### 2026-12-25: the event bus check in readiness only

- **Added:** the `EventBusInReadiness` post-processor among [baton's extensions](#what-stays-as-batons-extension).

### 2026-12-24: the unit of work is pyfly's, and one organization per open unit

- **Changed:** `shared/persistence/unit_of_work.py` (`PostgresUnitOfWork`) and the kernel's `UnitOfWork` protocol are
  replaced by `@transactional`, `@retry` and `TransactionTemplate`; `shared/kernel/transactions.py` keeps only the
  transaction settings and their binding.
- **Added:** among [baton's extensions](#what-stays-as-batons-extension), the check that refuses binding another
  organization or caller inside an open unit (`check_bindings_with`, `UnitSettings`, D826).

### 2026-12-24: two LISTEN connections, no policy cache

- **Changed:** a replica holds two LISTEN connections, the live fan-out's and the lesson cache's (D798); only the
  first is in readiness. `notify.py` has four channels: no replica caches project policies, so the policy channel
  and the policy cache are gone (D821).

### 2026-12-23: scheduled job runs

- **Added:** the scheduled job runs post-processor among [baton's extensions](#what-stays-as-batons-extension).

### 2026-12-21: the needs of R41 to R53

- **Added:** [The needs of multipurpose work, time travel and resilience](#the-needs-of-multipurpose-work-time-travel-and-resilience):
  which pyfly module serves each need and what stays baton's (ADR 0031 to ADR 0041).

### 2026-12-21: first version

- **Added:** the design of pyfly in every layer for D85: the component model, the patterns per layer, a decision for every
  pyfly module, the replacements, the extensions, the import rule, and the order of the move
  ([ADR 0028](../adr/0028-pyfly-native-implementation.md)).
