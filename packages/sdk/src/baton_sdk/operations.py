"""Typed operations of the firefly baton REST API, generated from contracts/openapi.yaml.

Do not edit: run ``uv run python packages/sdk/tools/generate_models.py`` after a contract change. Each method sends
one operation through :class:`baton_sdk.transport.Transport` and returns its answer as the generated model.
"""

# ruff: noqa: E501, I001
from __future__ import annotations

from collections.abc import Mapping, Sequence

from baton_sdk.transport import Transport, etag, segment, text
from baton_sdk.models import (
    AccountingTime,
    Activity,
    ActivityPage,
    ActivityStart,
    ActivityTransition,
    Agent,
    AgentPage,
    AgentUpdate,
    Approval,
    ApprovalCreate,
    ArchiveReason,
    AssignmentChange,
    AssignmentResult,
    AuthorizationStart,
    AwayPeriod,
    AwayPeriodCreate,
    AwayPeriodPage,
    Board,
    BoardCardPage,
    BoardLimits,
    BoardLimitsPut,
    BoardMove,
    Briefing,
    BrokerConfiguration,
    BrokerTokenRequest,
    BrokerTokenResponse,
    Calibration,
    ChainPage,
    ChangelogEntryPage,
    CheckCreate,
    CheckRequest,
    CheckResult,
    CheckpointCreate,
    CheckpointPage,
    Claim,
    ClaimBreak,
    ClaimOutcome,
    ClaimPage,
    ClaimRequest,
    ClaimTokenBody,
    ClaimsMap,
    Comment,
    CommentPage,
    CommentWrite,
    ConnectorTokenCreate,
    CorpusEntry,
    CorpusEntryCreate,
    CorpusEntryPage,
    CspReport,
    DataRequest,
    DataRequestCreate,
    DataRequestLink,
    DataRequestPage,
    Decide,
    Decision,
    DecisionCreate,
    DecisionPage,
    Delegation,
    DelegationCreate,
    DelegationPage,
    DeliveryPolicy,
    DeliveryPolicyPut,
    Dependency,
    DependencyCreate,
    Device,
    DeviceApproval,
    DeviceApprovalView,
    DeviceCodeRequest,
    DeviceCodeResponse,
    DevicePage,
    DeviceRevoke,
    DeviceUpdate,
    DistributionApply,
    DistributionPreview,
    DistributionResult,
    DocumentAlias,
    DocumentAliasCreate,
    DocumentAliasPage,
    EstimatesReport,
    Finding,
    FindingCreate,
    FindingPage,
    GitEvent,
    GroupMappings,
    GroupMappingsPut,
    Handoff,
    HandoffAccept,
    HandoffCreate,
    HandoffDecline,
    HandoffPage,
    Heartbeat,
    HeartbeatResult,
    HookAnswer,
    HookEvent,
    IdentityLink,
    IdentityLinkPage,
    IdentityLinksCreate,
    IdentityLinksCreated,
    IdentityProvider,
    IdentityProviderCreate,
    IdentityProviderPage,
    IdentityProviderTest,
    IdentityProviderUpdate,
    Import,
    ImportBatch,
    ImportCreate,
    ImportPage,
    ImportReport,
    ImportUpdate,
    InboxItem,
    InboxItemPage,
    Initiative,
    InitiativeContract,
    InitiativeContractWrite,
    InitiativeCreate,
    InitiativeJoin,
    InitiativePage,
    InitiativeUpdate,
    Invitation,
    InvitationCreate,
    InvitationPage,
    ItemDelegate,
    ItemTemplateMove,
    ItemTransition,
    ItemType,
    ItemTypeCreate,
    ItemTypeUpdate,
    JournalEntry,
    JournalEntryPage,
    JsonWebKeySet,
    Label,
    LabelCreate,
    LabelPage,
    Lane,
    LaneEnd,
    LaneStart,
    Lesson,
    LessonCreate,
    LessonMerge,
    LessonPage,
    LessonRecur,
    LessonRetire,
    LessonSupersede,
    LessonUpdate,
    LessonsConfirm,
    LessonsConfirmed,
    Me,
    MeUpdate,
    Member,
    MemberDataExport,
    MemberDeactivate,
    MemberEmailQuery,
    MemberIdentities,
    MemberMerge,
    MemberMergePreview,
    MemberPage,
    MemberUpdate,
    MemberWorkProfile,
    MergeReport,
    MergeResult,
    Meta,
    Milestone,
    MilestoneCreate,
    MilestonePage,
    MilestoneTransition,
    MilestoneUpdate,
    MoveResult,
    MyIdentityLink,
    Note,
    NoteSection,
    NoteSectionUpdate,
    OperationReport,
    Organization,
    OrganizationUpdate,
    OverviewReport,
    PersonConfirmationView,
    Plan,
    PlanAnchor,
    PlanApprove,
    PlanBodyCheck,
    PlanBodyCheckResult,
    PlanCreate,
    PlanPage,
    PlanRevise,
    PlanRevisionPage,
    PlanSettingsUpdate,
    PlanSupersede,
    PlanWork,
    PlanWorkChange,
    Playbook,
    PlaybookPage,
    PlaybookStart,
    Policy,
    PolicyPage,
    PolicyPut,
    Presence,
    Project,
    ProjectCreate,
    ProjectGrant,
    ProjectGrantPut,
    ProjectGrantRevoke,
    ProjectOverview,
    ProjectPage,
    ProjectReport,
    ProjectResolution,
    ProjectUpdate,
    ProtectedResourceMetadata,
    RecallRequest,
    RecallResult,
    ReconcileApply,
    ReconcileReport,
    ReplayBatch,
    ReplayResult,
    Request,
    RequestAnswer,
    RequestCreate,
    RequestDecline,
    RequestPage,
    Result,
    ResultCheck,
    ResultCreate,
    ResultPage,
    Risk,
    RiskWrite,
    Run,
    RunCarry,
    RunEnd,
    RunMessage,
    RunMessagePage,
    RunMessageSend,
    RunNote,
    RunPage,
    RunStart,
    RunnerEnvironment,
    RunnerEnvironmentCreate,
    RunnerEnvironmentPage,
    RunnerEnvironmentUpdate,
    SchemaPublish,
    SchemaValidation,
    SchemaValidationResult,
    SchemaVersion,
    SchemaVersionPage,
    SchemaWithdraw,
    SearchHitPage,
    ServiceAccount,
    ServiceAccountCreate,
    ServiceAccountPage,
    ServiceAccountUpdate,
    ServiceTokenCreate,
    Session,
    SessionEnd,
    SessionLogLine,
    SessionLogLinePage,
    SessionLogWrite,
    SessionPage,
    SessionStartRequest,
    SessionStarted,
    SignInChangeReason,
    SignInChosen,
    SignInOrganizations,
    SignInPolicy,
    SignInPolicyPreview,
    SignInPolicyPut,
    SignInSettings,
    SourceBind,
    SourceBinding,
    StandupReport,
    StateVerificationRequest,
    StateVerificationResult,
    StatusBlock,
    StatusBlockPost,
    Step,
    StepCheckpoint,
    StepCheckpointPage,
    StepReassign,
    StepResume,
    StepTransition,
    StepUpdate,
    StepsAdd,
    TakeInboxItem,
    TakeRequestCreate,
    TakeResult,
    Team,
    TeamCreate,
    TeamMember,
    TeamMemberPut,
    TeamMemberRemove,
    TeamPage,
    TeamUpdate,
    TeamView,
    Token,
    TokenExchangeRequest,
    TokenExchangeResponse,
    TokenPage,
    TokenRevoke,
    TokenSecret,
    TraceEdge,
    TraceLinkCreate,
    TracePage,
    VerificationRequest,
    VerificationResult,
    VerifiedDomain,
    VerifiedDomainCreate,
    VerifiedDomainPage,
    VerifiedDomainUpdate,
    WatchEventBatch,
    WatchResult,
    WhoReport,
    Withdraw,
    WithdrawNote,
    WorkItem,
    WorkItemCreate,
    WorkItemPage,
    WorkItemUpdate,
    WorkToHandOver,
    WorkUnitPage,
    Workstream,
    WorkstreamPut,
)


class Operations(Transport):
    """Every operation of contracts/openapi.yaml, one method each, in the contract's order."""

    def get_meta(self, *, organization: str | None = None) -> Meta:
        """Service information, limits and authentication endpoints (``GET /v1/meta``)."""
        return self.request("GET", "/v1/meta", authenticated=False, params={"organization": organization}).json()

    def report_csp_violation(self, body: CspReport, *, idempotency_key: str | None = None) -> None:
        """Take a browser's report of a console style the stricter trial policy would block (D237) (``POST /v1/csp-reports``)."""
        self.request(
            "POST",
            "/v1/csp-reports",
            json=body,
            idempotency_key=idempotency_key,
            authenticated=False,
        )
        return None

    def get_protected_resource_metadata(self) -> ProtectedResourceMetadata:
        """OAuth protected resource metadata of the MCP server (RFC 9728), at the root well-known path (``GET /.well-known/oauth-protected-resource``)."""
        return self.request("GET", "/.well-known/oauth-protected-resource", authenticated=False).json()

    def get_mcp_protected_resource_metadata(self) -> ProtectedResourceMetadata:
        """OAuth protected resource metadata of the MCP server (RFC 9728), at the path-suffixed well-known path (``GET /.well-known/oauth-protected-resource/mcp``)."""
        return self.request("GET", "/.well-known/oauth-protected-resource/mcp", authenticated=False).json()

    def get_mcp_full_set_protected_resource_metadata(self) -> ProtectedResourceMetadata:
        """OAuth protected resource metadata of the MCP server's full tool set (RFC 9728), for chat hosts (D209) (``GET /.well-known/oauth-protected-resource/mcp/all``)."""
        return self.request("GET", "/.well-known/oauth-protected-resource/mcp/all", authenticated=False).json()

    def list_sign_in_organizations(self) -> SignInOrganizations:
        """The organizations a person signing in belongs to (D160) (``GET /auth/organizations``)."""
        return self.request("GET", "/auth/organizations").json()

    def choose_sign_in_organization(self, slug: str, *, idempotency_key: str | None = None) -> SignInChosen:
        """Finish the console sign-in in one of the person's organizations (D160) (``POST /auth/organizations/{slug}:choose``)."""
        return self.request(
            "POST",
            f"/auth/organizations/{segment(slug)}:choose",
            idempotency_key=idempotency_key,
        ).json()

    def get_broker_configuration(self) -> BrokerConfiguration:
        """OpenID Provider metadata of baton's broker, for the MCP authorization server (ADR 0049) (``GET /auth/broker/.well-known/openid-configuration``)."""
        return self.request("GET", "/auth/broker/.well-known/openid-configuration", authenticated=False).json()

    def authorize_broker(
        self,
        *,
        response_type: str | None = None,
        client_id: str | None = None,
        redirect_uri: str | None = None,
        scope: str | None = None,
        state: str | None = None,
        nonce: str | None = None,
        code_challenge: str | None = None,
        code_challenge_method: str | None = None,
        login_hint: str | None = None,
    ) -> None:
        """Sign a person in for the MCP authorization server (OIDC authorization endpoint of the broker) (``GET /auth/broker/authorize``)."""
        self.request(
            "GET",
            "/auth/broker/authorize",
            authenticated=False,
            params={
                "response_type": response_type,
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "scope": scope,
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": code_challenge_method,
                "login_hint": login_hint,
            },
        )
        return None

    def broker_token(self, body: BrokerTokenRequest, *, idempotency_key: str | None = None) -> BrokerTokenResponse:
        """Exchange a broker code for an ID token (OIDC token endpoint of the broker) (``POST /auth/broker/token``)."""
        return self.request(
            "POST",
            "/auth/broker/token",
            form={key: str(value) for key, value in body.items()},
            idempotency_key=idempotency_key,
            authenticated=False,
        ).json()

    def get_broker_jwks(self) -> JsonWebKeySet:
        """The broker's signing keys (JWK Set) (``GET /auth/broker/jwks``)."""
        return self.request("GET", "/auth/broker/jwks", authenticated=False).json()

    def console_logout(self, *, idempotency_key: str | None = None) -> None:
        """End the console session (``POST /auth/logout``)."""
        self.request(
            "POST",
            "/auth/logout",
            idempotency_key=idempotency_key,
        )
        return None

    def request_device_code(self, body: DeviceCodeRequest, *, idempotency_key: str | None = None) -> DeviceCodeResponse:
        """Start a device login (RFC 8628 device authorization request) (``POST /v1/auth/device/code``)."""
        return self.request(
            "POST",
            "/v1/auth/device/code",
            form={key: str(value) for key, value in body.items()},
            idempotency_key=idempotency_key,
            authenticated=False,
        ).json()

    def get_device_approval(self, user_code: str) -> DeviceApprovalView:
        """Show a pending device login to the signed-in person (console) (``GET /v1/auth/device/requests/{userCode}``)."""
        return self.request("GET", f"/v1/auth/device/requests/{segment(user_code)}").json()

    def approve_device(self, body: DeviceApproval, *, idempotency_key: str | None = None) -> None:
        """Approve or deny a device login (console) (``POST /v1/auth/device/approve``)."""
        self.request(
            "POST",
            "/v1/auth/device/approve",
            json=body,
            idempotency_key=idempotency_key,
        )
        return None

    def get_person_confirmation(self, confirmation_id: str) -> PersonConfirmationView:
        """A person confirmation the device CLI asked for (ADR 0047) (``GET /v1/auth/confirmations/{confirmationId}``)."""
        return self.request("GET", f"/v1/auth/confirmations/{segment(confirmation_id)}").json()

    def approve_person_confirmation(
        self, confirmation_id: str, *, idempotency_key: str | None = None
    ) -> PersonConfirmationView:
        """Approve a person confirmation (console) (``POST /v1/auth/confirmations/{confirmationId}:approve``)."""
        return self.request(
            "POST",
            f"/v1/auth/confirmations/{segment(confirmation_id)}:approve",
            idempotency_key=idempotency_key,
        ).json()

    def decline_person_confirmation(
        self, confirmation_id: str, *, idempotency_key: str | None = None
    ) -> PersonConfirmationView:
        """Decline a person confirmation (console or the CLI that asked) (``POST /v1/auth/confirmations/{confirmationId}:decline``)."""
        return self.request(
            "POST",
            f"/v1/auth/confirmations/{segment(confirmation_id)}:decline",
            idempotency_key=idempotency_key,
        ).json()

    def exchange_token(
        self, body: TokenExchangeRequest, *, idempotency_key: str | None = None
    ) -> TokenExchangeResponse:
        """Later: Exchange a platform workload token for a runner token (RFC 8693) (``POST /v1/auth/token``)."""
        return self.request(
            "POST",
            "/v1/auth/token",
            form={key: str(value) for key, value in body.items()},
            idempotency_key=idempotency_key,
            authenticated=False,
        ).json()

    def get_me(self) -> Me:
        """The caller: member, organization, principal and, for the console, the CSRF token (``GET /v1/me``)."""
        return self.request("GET", "/v1/me").json()

    def update_me(self, body: MeUpdate, *, version: int | None = None, idempotency_key: str | None = None) -> Me:
        """Change your own display name or time zone (console only) (``PATCH /v1/me``)."""
        return self.request(
            "PATCH",
            "/v1/me",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def get_my_identity_link(self, link_id: str) -> MyIdentityLink:
        """A link an admin sent me, to move my sign-in to the organization's provider (R61.9) (``GET /v1/me/identity-links/{linkId}``)."""
        return self.request("GET", f"/v1/me/identity-links/{segment(link_id)}").json()

    def start_my_identity_link(self, link_id: str, *, idempotency_key: str | None = None) -> AuthorizationStart:
        """Sign in through the provider to link that identity to me (R61.9) (``POST /v1/me/identity-links/{linkId}:start``)."""
        return self.request(
            "POST",
            f"/v1/me/identity-links/{segment(link_id)}:start",
            idempotency_key=idempotency_key,
        ).json()

    def get_organization(self, *, as_of: str | None = None, min_position: int | str | None = None) -> Organization:
        """Read the organization (``GET /v1/organization``)."""
        return self.request(
            "GET", "/v1/organization", params={"as_of": as_of}, headers={"Baton-Min-Position": text(min_position)}
        ).json()

    def update_organization(
        self, body: OrganizationUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Organization:
        """Change settings, surfaces, retention or legal hold (``PATCH /v1/organization``)."""
        return self.request(
            "PATCH",
            "/v1/organization",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def get_sign_in_settings(
        self, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> SignInSettings:
        """The organization's sign-in: its provider, verified domains, policy and notices (R61) (``GET /v1/organization/sign-in``)."""
        return self.request(
            "GET",
            "/v1/organization/sign-in",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def put_sign_in_policy(
        self, body: SignInPolicyPut, *, version: int | None = None, idempotency_key: str | None = None
    ) -> SignInPolicy:
        """Require the provider or not, name break-glass admins, set the suspension window (R61.8, R61.10) (``PUT /v1/organization/sign-in/policy``)."""
        return self.request(
            "PUT",
            "/v1/organization/sign-in/policy",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def preview_sign_in_policy(self, *, suspend_after_days: int) -> SignInPolicyPreview:
        """Count the members a suspension window would stop at once, before putSignInPolicy saves it (R61.10, D347) (``GET /v1/organization/sign-in/policy:preview``)."""
        return self.request(
            "GET", "/v1/organization/sign-in/policy:preview", params={"suspend_after_days": suspend_after_days}
        ).json()

    def list_identity_providers(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        include_removed: bool | None = None,
        min_position: int | str | None = None,
    ) -> IdentityProviderPage:
        """List the organization's providers (R61.1) (``GET /v1/organization/identity-providers``)."""
        return self.request(
            "GET",
            "/v1/organization/identity-providers",
            params={"cursor": cursor, "limit": limit, "as_of": as_of, "include_removed": include_removed},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_identity_provider(
        self, body: IdentityProviderCreate, *, idempotency_key: str | None = None
    ) -> IdentityProvider:
        """Add the organization's provider: Entra ID, Google Workspace or another OIDC provider (R61.2) (``POST /v1/organization/identity-providers``)."""
        return self.request(
            "POST",
            "/v1/organization/identity-providers",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_identity_provider(
        self, provider_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> IdentityProvider:
        """Read the provider: live settings, staged settings, the secret's last 4 characters and end date, the last test (``GET /v1/organization/identity-providers/{providerId}``)."""
        return self.request(
            "GET",
            f"/v1/organization/identity-providers/{segment(provider_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_identity_provider(
        self,
        provider_id: str,
        body: IdentityProviderUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> IdentityProvider:
        """Change the provider's settings or secret (R61.2, R61.4) (``PATCH /v1/organization/identity-providers/{providerId}``)."""
        return self.request(
            "PATCH",
            f"/v1/organization/identity-providers/{segment(provider_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def test_identity_provider(self, provider_id: str, *, idempotency_key: str | None = None) -> IdentityProviderTest:
        """Test sign-in: check discovery and keys, then sign in once through the provider (R61.3) (``POST /v1/organization/identity-providers/{providerId}:test``)."""
        return self.request(
            "POST",
            f"/v1/organization/identity-providers/{segment(provider_id)}:test",
            idempotency_key=idempotency_key,
        ).json()

    def get_identity_provider_test(self, provider_id: str, test_id: str) -> IdentityProviderTest:
        """Read a test sign-in's result (R61.3) (``GET /v1/organization/identity-providers/{providerId}/tests/{testId}``)."""
        return self.request(
            "GET", f"/v1/organization/identity-providers/{segment(provider_id)}/tests/{segment(test_id)}"
        ).json()

    def enable_identity_provider(
        self,
        provider_id: str,
        body: SignInChangeReason,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> IdentityProvider:
        """Turn the provider on (R61.4) (``POST /v1/organization/identity-providers/{providerId}:enable``)."""
        return self.request(
            "POST",
            f"/v1/organization/identity-providers/{segment(provider_id)}:enable",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def disable_identity_provider(
        self,
        provider_id: str,
        body: SignInChangeReason,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> IdentityProvider:
        """Turn the provider off (R61.4) (``POST /v1/organization/identity-providers/{providerId}:disable``)."""
        return self.request(
            "POST",
            f"/v1/organization/identity-providers/{segment(provider_id)}:disable",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def remove_identity_provider(
        self,
        provider_id: str,
        body: SignInChangeReason,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> IdentityProvider:
        """Remove a provider that is off (``POST /v1/organization/identity-providers/{providerId}:remove``)."""
        return self.request(
            "POST",
            f"/v1/organization/identity-providers/{segment(provider_id)}:remove",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def list_group_mappings(
        self, provider_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> GroupMappings:
        """The provider's group mappings to teams (R61.7) (``GET /v1/organization/identity-providers/{providerId}/group-mappings``)."""
        return self.request(
            "GET",
            f"/v1/organization/identity-providers/{segment(provider_id)}/group-mappings",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def put_group_mappings(
        self,
        provider_id: str,
        body: GroupMappingsPut,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> GroupMappings:
        """Replace the provider's group mappings (R61.7) (``PUT /v1/organization/identity-providers/{providerId}/group-mappings``)."""
        return self.request(
            "PUT",
            f"/v1/organization/identity-providers/{segment(provider_id)}/group-mappings",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def list_verified_domains(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> VerifiedDomainPage:
        """The organization's claimed and verified email domains (R61.5) (``GET /v1/organization/domains``)."""
        return self.request(
            "GET",
            "/v1/organization/domains",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def add_verified_domain(self, body: VerifiedDomainCreate, *, idempotency_key: str | None = None) -> VerifiedDomain:
        """Claim an email domain and get the DNS record that proves it (R61.5) (``POST /v1/organization/domains``)."""
        return self.request(
            "POST",
            "/v1/organization/domains",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def update_verified_domain(
        self,
        domain_id: str,
        body: VerifiedDomainUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> VerifiedDomain:
        """Turn joining through a verified domain on or off (R61.6) (``PATCH /v1/organization/domains/{domainId}``)."""
        return self.request(
            "PATCH",
            f"/v1/organization/domains/{segment(domain_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def verify_domain(self, domain_id: str, *, idempotency_key: str | None = None) -> VerifiedDomain:
        """Look up the domain's TXT record now (R61.5) (``POST /v1/organization/domains/{domainId}:verify``)."""
        return self.request(
            "POST",
            f"/v1/organization/domains/{segment(domain_id)}:verify",
            idempotency_key=idempotency_key,
        ).json()

    def remove_verified_domain(
        self, domain_id: str, body: SignInChangeReason, *, idempotency_key: str | None = None
    ) -> None:
        """Give up a domain (``POST /v1/organization/domains/{domainId}:remove``)."""
        self.request(
            "POST",
            f"/v1/organization/domains/{segment(domain_id)}:remove",
            json=body,
            idempotency_key=idempotency_key,
        )
        return None

    def list_identity_links(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        state: str | None = None,
        min_position: int | str | None = None,
    ) -> IdentityLinkPage:
        """Links sent to members to move them to the provider (R61.9) (``GET /v1/organization/identity-links``)."""
        return self.request(
            "GET",
            "/v1/organization/identity-links",
            params={"cursor": cursor, "limit": limit, "as_of": as_of, "state": state},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_identity_links(
        self, body: IdentityLinksCreate, *, idempotency_key: str | None = None
    ) -> IdentityLinksCreated:
        """Create a link for each member who should move to the provider (R61.9, D296) (``POST /v1/organization/identity-links``)."""
        return self.request(
            "POST",
            "/v1/organization/identity-links",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def revoke_identity_link(self, link_id: str, *, idempotency_key: str | None = None) -> IdentityLink:
        """Revoke an open link (``POST /v1/organization/identity-links/{linkId}:revoke``)."""
        return self.request(
            "POST",
            f"/v1/organization/identity-links/{segment(link_id)}:revoke",
            idempotency_key=idempotency_key,
        ).json()

    def list_teams(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> TeamPage:
        """List teams with their members (``GET /v1/teams``)."""
        return self.request(
            "GET",
            "/v1/teams",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_team(self, body: TeamCreate, *, idempotency_key: str | None = None) -> Team:
        """Create a team (``POST /v1/teams``)."""
        return self.request(
            "POST",
            "/v1/teams",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_team(self, team_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> Team:
        """Read a team with its members (``GET /v1/teams/{teamId}``)."""
        return self.request(
            "GET",
            f"/v1/teams/{segment(team_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_team(
        self, team_id: str, body: TeamUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Team:
        """Rename or archive a team (``PATCH /v1/teams/{teamId}``)."""
        return self.request(
            "PATCH",
            f"/v1/teams/{segment(team_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def add_team_member(
        self, team_id: str, member_id: str, body: TeamMemberPut, *, idempotency_key: str | None = None
    ) -> TeamMember:
        """Add a member to a team or change their team role (``PUT /v1/teams/{teamId}/members/{memberId}``)."""
        return self.request(
            "PUT",
            f"/v1/teams/{segment(team_id)}/members/{segment(member_id)}",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def remove_team_member(
        self, team_id: str, member_id: str, body: TeamMemberRemove | None = None, *, idempotency_key: str | None = None
    ) -> None:
        """Remove a member from a team (``DELETE /v1/teams/{teamId}/members/{memberId}``)."""
        self.request(
            "DELETE",
            f"/v1/teams/{segment(team_id)}/members/{segment(member_id)}",
            json=body,
            idempotency_key=idempotency_key,
        )
        return None

    def preview_team_member_removal(
        self, team_id: str, member_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> WorkToHandOver:
        """A member's open work that moves if they leave a team or become one of its viewers (R59.4, D200) (``GET /v1/teams/{teamId}/members/{memberId}:removal-preview``)."""
        return self.request(
            "GET",
            f"/v1/teams/{segment(team_id)}/members/{segment(member_id)}:removal-preview",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_members(
        self,
        *,
        status: str | None = None,
        team: str | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> MemberPage:
        """List members (``GET /v1/members``)."""
        return self.request(
            "GET",
            "/v1/members",
            params={"status": status, "team": team, "q": q, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def find_member_by_email(self, body: MemberEmailQuery, *, idempotency_key: str | None = None) -> MemberPage:
        """Find the member with an email (``POST /v1/members:find-by-email``)."""
        return self.request(
            "POST",
            "/v1/members:find-by-email",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_member(self, member_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> Member:
        """Read a member (``GET /v1/members/{memberId}``)."""
        return self.request(
            "GET",
            f"/v1/members/{segment(member_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_member(
        self, member_id: str, body: MemberUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Member:
        """Change a member's role, name or time zone (admins; members change their own with updateMe) (``PATCH /v1/members/{memberId}``)."""
        return self.request(
            "PATCH",
            f"/v1/members/{segment(member_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def set_member_work(
        self, member_id: str, body: MemberWorkProfile, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Member:
        """Set a person's capacity and capabilities (R59.5, D158) (``PUT /v1/members/{memberId}/work-profile``)."""
        return self.request(
            "PUT",
            f"/v1/members/{segment(member_id)}/work-profile",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def list_away_periods(
        self,
        member_id: str,
        *,
        from_: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> AwayPeriodPage:
        """A person's away periods (R59.7) (``GET /v1/members/{memberId}/away-periods``)."""
        return self.request(
            "GET",
            f"/v1/members/{segment(member_id)}/away-periods",
            params={"from": from_, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def add_away_period(
        self, member_id: str, body: AwayPeriodCreate, *, idempotency_key: str | None = None
    ) -> AwayPeriod:
        """Mark an away period (R59.7) (``POST /v1/members/{memberId}/away-periods``)."""
        return self.request(
            "POST",
            f"/v1/members/{segment(member_id)}/away-periods",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def remove_away_period(self, member_id: str, away_period_id: str, *, idempotency_key: str | None = None) -> None:
        """Remove an away period (R59.7) (``DELETE /v1/members/{memberId}/away-periods/{awayPeriodId}``)."""
        self.request(
            "DELETE",
            f"/v1/members/{segment(member_id)}/away-periods/{segment(away_period_id)}",
            idempotency_key=idempotency_key,
        )
        return None

    def deactivate_member(
        self, member_id: str, body: MemberDeactivate, *, idempotency_key: str | None = None
    ) -> Member:
        """Deactivate a member and hand their work to a successor (UC-22) (``POST /v1/members/{memberId}:deactivate``)."""
        return self.request(
            "POST",
            f"/v1/members/{segment(member_id)}:deactivate",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def reactivate_member(self, member_id: str, *, idempotency_key: str | None = None) -> Member:
        """Reactivate a deactivated member (``POST /v1/members/{memberId}:reactivate``)."""
        return self.request(
            "POST",
            f"/v1/members/{segment(member_id)}:reactivate",
            idempotency_key=idempotency_key,
        ).json()

    def preview_member_merge(self, member_id: str, *, into: str) -> MemberMergePreview:
        """Count what a merge of this import placeholder would attribute to another member (R32.3, D62) (``GET /v1/members/{memberId}:merge-preview``)."""
        return self.request("GET", f"/v1/members/{segment(member_id)}:merge-preview", params={"into": into}).json()

    def merge_member(self, member_id: str, body: MemberMerge, *, idempotency_key: str | None = None) -> Member:
        """Merge an import placeholder into a real member (R32.3) (``POST /v1/members/{memberId}:merge``)."""
        return self.request(
            "POST",
            f"/v1/members/{segment(member_id)}:merge",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_member_identities(
        self, member_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> MemberIdentities:
        """The provider identities linked to a member (R61.9) (``GET /v1/members/{memberId}/identities``)."""
        return self.request(
            "GET",
            f"/v1/members/{segment(member_id)}/identities",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def unlink_member_identity(
        self, member_id: str, identity_id: str, body: SignInChangeReason, *, idempotency_key: str | None = None
    ) -> None:
        """Unlink a wrong provider identity from a member (``POST /v1/members/{memberId}/identities/{identityId}:unlink``)."""
        self.request(
            "POST",
            f"/v1/members/{segment(member_id)}/identities/{segment(identity_id)}:unlink",
            json=body,
            idempotency_key=idempotency_key,
        )
        return None

    def list_invitations(
        self, *, cursor: str | None = None, limit: int | None = None, min_position: int | str | None = None
    ) -> InvitationPage:
        """List open invitations (``GET /v1/invitations``)."""
        return self.request(
            "GET",
            "/v1/invitations",
            params={"cursor": cursor, "limit": limit},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_invitation(self, body: InvitationCreate, *, idempotency_key: str | None = None) -> Invitation:
        """Invite a person by email (``POST /v1/invitations``)."""
        return self.request(
            "POST",
            "/v1/invitations",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def delete_invitation(self, invitation_id: str, *, idempotency_key: str | None = None) -> None:
        """Withdraw an invitation (``DELETE /v1/invitations/{invitationId}``)."""
        self.request(
            "DELETE",
            f"/v1/invitations/{segment(invitation_id)}",
            idempotency_key=idempotency_key,
        )
        return None

    def list_service_accounts(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ServiceAccountPage:
        """List service accounts (``GET /v1/service-accounts``)."""
        return self.request(
            "GET",
            "/v1/service-accounts",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_service_account(
        self, body: ServiceAccountCreate, *, idempotency_key: str | None = None
    ) -> ServiceAccount:
        """Create a service account (``POST /v1/service-accounts``)."""
        return self.request(
            "POST",
            "/v1/service-accounts",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def update_service_account(
        self,
        service_account_id: str,
        body: ServiceAccountUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> ServiceAccount:
        """Disable or enable a service account (``PATCH /v1/service-accounts/{serviceAccountId}``)."""
        return self.request(
            "PATCH",
            f"/v1/service-accounts/{segment(service_account_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def create_service_account_token(
        self, service_account_id: str, body: ServiceTokenCreate, *, idempotency_key: str | None = None
    ) -> TokenSecret:
        """Issue a service account token (shown once) (``POST /v1/service-accounts/{serviceAccountId}/tokens``)."""
        return self.request(
            "POST",
            f"/v1/service-accounts/{segment(service_account_id)}/tokens",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_delegations(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> DelegationPage:
        """List delegations the caller granted (admins: all) (``GET /v1/delegations``)."""
        return self.request(
            "GET",
            "/v1/delegations",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_delegation(self, body: DelegationCreate, *, idempotency_key: str | None = None) -> Delegation:
        """Let a service account act on the caller's behalf (D11) (``POST /v1/delegations``)."""
        return self.request(
            "POST",
            "/v1/delegations",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def revoke_delegation(self, delegation_id: str, *, idempotency_key: str | None = None) -> Delegation:
        """Revoke a delegation and its tokens (``POST /v1/delegations/{delegationId}:revoke``)."""
        return self.request(
            "POST",
            f"/v1/delegations/{segment(delegation_id)}:revoke",
            idempotency_key=idempotency_key,
        ).json()

    def create_delegated_token(self, delegation_id: str, *, idempotency_key: str | None = None) -> TokenSecret:
        """The service account obtains a delegated token (subject: the member, actor: the service account) (``POST /v1/delegations/{delegationId}/tokens``)."""
        return self.request(
            "POST",
            f"/v1/delegations/{segment(delegation_id)}/tokens",
            idempotency_key=idempotency_key,
        ).json()

    def list_agents(
        self,
        *,
        member: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> AgentPage:
        """List agents (own; admins and auditors: all) (``GET /v1/agents``)."""
        return self.request(
            "GET",
            "/v1/agents",
            params={"member": member, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_agent(
        self, agent_id: str, body: AgentUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Agent:
        """Change an agent's label, capabilities or surfaces (R1.3, R46.1) (``PATCH /v1/agents/{agentId}``)."""
        return self.request(
            "PATCH",
            f"/v1/agents/{segment(agent_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def list_devices(
        self,
        *,
        member: str | None = None,
        status: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> DevicePage:
        """List devices (own; admins and auditors: all) (``GET /v1/devices``)."""
        return self.request(
            "GET",
            "/v1/devices",
            params={"member": member, "status": status, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_device(self, device_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> Device:
        """Read a device (``GET /v1/devices/{deviceId}``)."""
        return self.request(
            "GET",
            f"/v1/devices/{segment(device_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_device(
        self, device_id: str, body: DeviceUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Device:
        """Rename a device (``PATCH /v1/devices/{deviceId}``)."""
        return self.request(
            "PATCH",
            f"/v1/devices/{segment(device_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def revoke_device(self, device_id: str, body: DeviceRevoke, *, idempotency_key: str | None = None) -> Device:
        """Mark a device lost or revoked: every token fails within 5 seconds (UC-21) (``POST /v1/devices/{deviceId}:revoke``)."""
        return self.request(
            "POST",
            f"/v1/devices/{segment(device_id)}:revoke",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_tokens(
        self,
        *,
        device: str | None = None,
        kind: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> TokenPage:
        """List tokens (own; admins: all) without secrets (``GET /v1/tokens``)."""
        return self.request(
            "GET",
            "/v1/tokens",
            params={"device": device, "kind": kind, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def revoke_token(self, token_id: str, body: TokenRevoke, *, idempotency_key: str | None = None) -> Token:
        """Revoke one token, optionally reported compromised (EC-13) (``POST /v1/tokens/{tokenId}:revoke``)."""
        return self.request(
            "POST",
            f"/v1/tokens/{segment(token_id)}:revoke",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def rotate_token(self, *, idempotency_key: str | None = None) -> TokenSecret:
        """Rotate the caller's device token (old one valid for 10 more minutes) (``POST /v1/tokens/current:rotate``)."""
        return self.request(
            "POST",
            "/v1/tokens/current:rotate",
            idempotency_key=idempotency_key,
        ).json()

    def create_connector_token(self, body: ConnectorTokenCreate, *, idempotency_key: str | None = None) -> TokenSecret:
        """Issue a Claude connector header token for the caller (shown once; D45) (``POST /v1/connector-tokens``)."""
        return self.request(
            "POST",
            "/v1/connector-tokens",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_runner_environments(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> RunnerEnvironmentPage:
        """Later: List mapped cloud runner environments (``GET /v1/runner-environments``)."""
        return self.request(
            "GET",
            "/v1/runner-environments",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_runner_environment(
        self, body: RunnerEnvironmentCreate, *, idempotency_key: str | None = None
    ) -> RunnerEnvironment:
        """Later: Map a cloud runner environment to the organization (R38.8) (``POST /v1/runner-environments``)."""
        return self.request(
            "POST",
            "/v1/runner-environments",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def update_runner_environment(
        self,
        environment_id: str,
        body: RunnerEnvironmentUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> RunnerEnvironment:
        """Later: Enable, disable or rename a runner environment (``PATCH /v1/runner-environments/{environmentId}``)."""
        return self.request(
            "PATCH",
            f"/v1/runner-environments/{segment(environment_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def list_projects(
        self,
        *,
        status: str | None = None,
        team: str | None = None,
        tag: str | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ProjectPage:
        """List projects the caller may see (``GET /v1/projects``)."""
        return self.request(
            "GET",
            "/v1/projects",
            params={
                "status": status,
                "team": team,
                "tag": tag,
                "q": q,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_project(self, body: ProjectCreate, *, idempotency_key: str | None = None) -> Project:
        """Register a project (``POST /v1/projects``)."""
        return self.request(
            "POST",
            "/v1/projects",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def resolve_project(
        self,
        *,
        key: str | None = None,
        remote: str | None = None,
        path: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ProjectResolution:
        """Resolve a project by key or by repository remote and path (session start, R2.2) (``GET /v1/projects:resolve``)."""
        return self.request(
            "GET",
            "/v1/projects:resolve",
            params={"key": key, "remote": remote, "path": path, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_project(
        self, project_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> Project:
        """Read a project (``GET /v1/projects/{projectId}``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_project(
        self, project_id: str, body: ProjectUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Project:
        """Change project fields (status, priority, milestone, due, tags, stack, commands) (``PATCH /v1/projects/{projectId}``)."""
        return self.request(
            "PATCH",
            f"/v1/projects/{segment(project_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def archive_project(
        self, project_id: str, body: ArchiveReason | None = None, *, idempotency_key: str | None = None
    ) -> Project:
        """Archive a project (read-only, no claims: R21.5) (``POST /v1/projects/{projectId}:archive``)."""
        return self.request(
            "POST",
            f"/v1/projects/{segment(project_id)}:archive",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def unarchive_project(
        self, project_id: str, body: ArchiveReason | None = None, *, idempotency_key: str | None = None
    ) -> Project:
        """Unarchive a project (``POST /v1/projects/{projectId}:unarchive``)."""
        return self.request(
            "POST",
            f"/v1/projects/{segment(project_id)}:unarchive",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def preview_project_move(
        self, project_id: str, *, team: str, min_position: int | str | None = None
    ) -> WorkToHandOver:
        """Who loses their role if a project moves to another team, and their open work (R58.3) (``GET /v1/projects/{projectId}:move-preview``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}:move-preview",
            params={"team": team},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_milestones(
        self,
        project_id: str,
        *,
        state: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> MilestonePage:
        """A project's milestones (R58.5) (``GET /v1/projects/{projectId}/milestones``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/milestones",
            params={"state": state, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_milestone(
        self, project_id: str, body: MilestoneCreate, *, idempotency_key: str | None = None
    ) -> Milestone:
        """Add a milestone to a project (R58.5) (``POST /v1/projects/{projectId}/milestones``)."""
        return self.request(
            "POST",
            f"/v1/projects/{segment(project_id)}/milestones",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_milestone(
        self, milestone_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> Milestone:
        """A milestone with its counts (R58.5) (``GET /v1/milestones/{milestoneId}``)."""
        return self.request(
            "GET",
            f"/v1/milestones/{segment(milestone_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_milestone(
        self,
        milestone_id: str,
        body: MilestoneUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> Milestone:
        """Rename a milestone, or change its due date or description (``PATCH /v1/milestones/{milestoneId}``)."""
        return self.request(
            "PATCH",
            f"/v1/milestones/{segment(milestone_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def transition_milestone(
        self, milestone_id: str, body: MilestoneTransition, *, idempotency_key: str | None = None
    ) -> Milestone:
        """Close, cancel or reopen a milestone (R58.5) (``POST /v1/milestones/{milestoneId}/transitions``)."""
        return self.request(
            "POST",
            f"/v1/milestones/{segment(milestone_id)}/transitions",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_bindings(
        self, project_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> list[SourceBinding]:
        """List the project's source bindings (``GET /v1/projects/{projectId}/sources``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/sources",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def bind_source(self, project_id: str, body: SourceBind, *, idempotency_key: str | None = None) -> SourceBinding:
        """Bind a git source or document library, optionally by path prefix (R2.3) (``POST /v1/projects/{projectId}/sources``)."""
        return self.request(
            "POST",
            f"/v1/projects/{segment(project_id)}/sources",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def unbind_source(self, project_id: str, binding_id: str, *, idempotency_key: str | None = None) -> None:
        """Unbind a source (``DELETE /v1/projects/{projectId}/sources/{bindingId}``)."""
        self.request(
            "DELETE",
            f"/v1/projects/{segment(project_id)}/sources/{segment(binding_id)}",
            idempotency_key=idempotency_key,
        )
        return None

    def list_project_grants(
        self, project_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> list[ProjectGrant]:
        """List explicit project grants (``GET /v1/projects/{projectId}/grants``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/grants",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def put_project_grant(
        self, project_id: str, member_id: str, body: ProjectGrantPut, *, idempotency_key: str | None = None
    ) -> ProjectGrant:
        """Grant viewer, contributor or maintainer rights to a member outside the team (OQ-18, D200) (``PUT /v1/projects/{projectId}/grants/{memberId}``)."""
        return self.request(
            "PUT",
            f"/v1/projects/{segment(project_id)}/grants/{segment(member_id)}",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def delete_project_grant(self, project_id: str, member_id: str, *, idempotency_key: str | None = None) -> None:
        """Remove a project grant that leaves no open work behind (``DELETE /v1/projects/{projectId}/grants/{memberId}``)."""
        self.request(
            "DELETE",
            f"/v1/projects/{segment(project_id)}/grants/{segment(member_id)}",
            idempotency_key=idempotency_key,
        )
        return None

    def revoke_project_grant(
        self, project_id: str, member_id: str, body: ProjectGrantRevoke, *, idempotency_key: str | None = None
    ) -> None:
        """Revoke a project grant and hand over the member's open work (D201) (``POST /v1/projects/{projectId}/grants/{memberId}:revoke``)."""
        self.request(
            "POST",
            f"/v1/projects/{segment(project_id)}/grants/{segment(member_id)}:revoke",
            json=body,
            idempotency_key=idempotency_key,
        )
        return None

    def preview_project_grant_revoke(
        self, project_id: str, member_id: str, *, min_position: int | str | None = None
    ) -> WorkToHandOver:
        """A member's open work that moves if their project grant is revoked or lowered to viewer (D201) (``GET /v1/projects/{projectId}/grants/{memberId}:revoke-preview``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/grants/{segment(member_id)}:revoke-preview",
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_note(self, project_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> Note:
        """Read the handoff note: sections with versions, and the generated part (``GET /v1/projects/{projectId}/note``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/note",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_note_markdown(
        self, project_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> str:
        """Read the handoff note: sections with versions, and the generated part, as Markdown for a handoff note (``GET /v1/projects/{projectId}/note``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/note",
            params={"format": "markdown", "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def update_note_section(
        self,
        project_id: str,
        section: str,
        body: NoteSectionUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> NoteSection:
        """Change one note section against the version read (R21.2, R21.3) (``PUT /v1/projects/{projectId}/note/sections/{section}``)."""
        return self.request(
            "PUT",
            f"/v1/projects/{segment(project_id)}/note/sections/{segment(section)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def get_project_policy(
        self, project_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> Policy:
        """Read the effective project policy and its version (``GET /v1/projects/{projectId}/policy``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/policy",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def put_project_policy(
        self, project_id: str, body: PolicyPut, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Policy:
        """Change the project policy with a reason (R8.2) (``PUT /v1/projects/{projectId}/policy``)."""
        return self.request(
            "PUT",
            f"/v1/projects/{segment(project_id)}/policy",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def list_policy_versions(
        self,
        project_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> PolicyPage:
        """List policy versions (``GET /v1/projects/{projectId}/policy/versions``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/policy/versions",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_policy_defaults(self, *, as_of: str | None = None, min_position: int | str | None = None) -> Policy:
        """Read the organization's policy defaults (``GET /v1/policy-defaults``)."""
        return self.request(
            "GET", "/v1/policy-defaults", params={"as_of": as_of}, headers={"Baton-Min-Position": text(min_position)}
        ).json()

    def put_policy_defaults(
        self, body: PolicyPut, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Policy:
        """Change the organization's policy defaults (``PUT /v1/policy-defaults``)."""
        return self.request(
            "PUT",
            "/v1/policy-defaults",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def get_delivery_policy(
        self, project_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> DeliveryPolicy:
        """Read the project's delivery policy document (R30.1) (``GET /v1/projects/{projectId}/delivery-policy``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/delivery-policy",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def put_delivery_policy(
        self,
        project_id: str,
        body: DeliveryPolicyPut,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> DeliveryPolicy:
        """Revise the project's delivery policy document with a reason (``PUT /v1/projects/{projectId}/delivery-policy``)."""
        return self.request(
            "PUT",
            f"/v1/projects/{segment(project_id)}/delivery-policy",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def get_claims_map(
        self,
        project_id: str,
        *,
        source: str | None = None,
        under: str | None = None,
        depth: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ClaimsMap:
        """The claims map: claimed and recently touched paths, from records only (OQ-8) (``GET /v1/projects/{projectId}/claims-map``)."""
        return self.request(
            "GET",
            f"/v1/projects/{segment(project_id)}/claims-map",
            params={"source": source, "under": under, "depth": depth, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_reconcile_report(self, project_id: str) -> ReconcileReport:
        """Items in progress without a lock, open items of merged branches, duplicates (R24.6) (``GET /v1/projects/{projectId}/reconcile``)."""
        return self.request("GET", f"/v1/projects/{segment(project_id)}/reconcile").json()

    def apply_reconcile(
        self, project_id: str, body: ReconcileApply, *, idempotency_key: str | None = None
    ) -> ReconcileReport:
        """Apply the reconcile fixes (``POST /v1/projects/{projectId}/reconcile``)."""
        return self.request(
            "POST",
            f"/v1/projects/{segment(project_id)}/reconcile",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def report_merge(self, body: MergeReport, *, idempotency_key: str | None = None) -> MergeResult:
        """Report a merged branch: its open items become done with the merge as evidence (R24.7) (``POST /v1/merges``)."""
        return self.request(
            "POST",
            "/v1/merges",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def report_operation(self, body: OperationReport, *, idempotency_key: str | None = None) -> None:
        """Report a devkit operation (worktree removal, cleanup, adoption) to the organization journal (``POST /v1/operations``)."""
        self.request(
            "POST",
            "/v1/operations",
            json=body,
            idempotency_key=idempotency_key,
        )
        return None

    def list_initiatives(
        self,
        *,
        status: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> InitiativePage:
        """List initiatives (``GET /v1/initiatives``)."""
        return self.request(
            "GET",
            "/v1/initiatives",
            params={"status": status, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_initiative(self, body: InitiativeCreate, *, idempotency_key: str | None = None) -> Initiative:
        """Create an initiative (``POST /v1/initiatives``)."""
        return self.request(
            "POST",
            "/v1/initiatives",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_initiative(
        self, initiative_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> Initiative:
        """Read an initiative (``GET /v1/initiatives/{initiativeId}``)."""
        return self.request(
            "GET",
            f"/v1/initiatives/{segment(initiative_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_initiative(
        self,
        initiative_id: str,
        body: InitiativeUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> Initiative:
        """Change an initiative (members only: R22.2) (``PATCH /v1/initiatives/{initiativeId}``)."""
        return self.request(
            "PATCH",
            f"/v1/initiatives/{segment(initiative_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def join_initiative(
        self, initiative_id: str, body: InitiativeJoin, *, idempotency_key: str | None = None
    ) -> Workstream:
        """Add a member project (``POST /v1/initiatives/{initiativeId}/projects``)."""
        return self.request(
            "POST",
            f"/v1/initiatives/{segment(initiative_id)}/projects",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def leave_initiative(self, initiative_id: str, project_id: str, *, idempotency_key: str | None = None) -> None:
        """Remove a member project (``DELETE /v1/initiatives/{initiativeId}/projects/{projectId}``)."""
        self.request(
            "DELETE",
            f"/v1/initiatives/{segment(initiative_id)}/projects/{segment(project_id)}",
            idempotency_key=idempotency_key,
        )
        return None

    def put_workstream(
        self,
        initiative_id: str,
        project_id: str,
        body: WorkstreamPut,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> Workstream:
        """Change a project's workstream (``PUT /v1/initiatives/{initiativeId}/workstreams/{projectId}``)."""
        return self.request(
            "PUT",
            f"/v1/initiatives/{segment(initiative_id)}/workstreams/{segment(project_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def update_initiative_section(
        self,
        initiative_id: str,
        section: str,
        body: NoteSectionUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> NoteSection:
        """Change one authored section of an initiative against the version read (D130) (``PUT /v1/initiatives/{initiativeId}/sections/{section}``)."""
        return self.request(
            "PUT",
            f"/v1/initiatives/{segment(initiative_id)}/sections/{segment(section)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def create_initiative_contract(
        self, initiative_id: str, body: InitiativeContractWrite, *, idempotency_key: str | None = None
    ) -> InitiativeContract:
        """Record an API, event or version contract (``POST /v1/initiatives/{initiativeId}/contracts``)."""
        return self.request(
            "POST",
            f"/v1/initiatives/{segment(initiative_id)}/contracts",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def update_initiative_contract(
        self,
        initiative_id: str,
        contract_id: str,
        body: InitiativeContractWrite,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> InitiativeContract:
        """Change a contract (``PUT /v1/initiatives/{initiativeId}/contracts/{contractId}``)."""
        return self.request(
            "PUT",
            f"/v1/initiatives/{segment(initiative_id)}/contracts/{segment(contract_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def create_risk(self, initiative_id: str, body: RiskWrite, *, idempotency_key: str | None = None) -> Risk:
        """Record a risk (``POST /v1/initiatives/{initiativeId}/risks``)."""
        return self.request(
            "POST",
            f"/v1/initiatives/{segment(initiative_id)}/risks",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def update_risk(
        self,
        initiative_id: str,
        risk_id: str,
        body: RiskWrite,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> Risk:
        """Change a risk (``PUT /v1/initiatives/{initiativeId}/risks/{riskId}``)."""
        return self.request(
            "PUT",
            f"/v1/initiatives/{segment(initiative_id)}/risks/{segment(risk_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def get_initiative_delivery_policy(
        self, initiative_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> DeliveryPolicy:
        """Read the initiative's delivery policy document (``GET /v1/initiatives/{initiativeId}/delivery-policy``)."""
        return self.request(
            "GET",
            f"/v1/initiatives/{segment(initiative_id)}/delivery-policy",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def put_initiative_delivery_policy(
        self,
        initiative_id: str,
        body: DeliveryPolicyPut,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> DeliveryPolicy:
        """Revise the initiative's delivery policy document (``PUT /v1/initiatives/{initiativeId}/delivery-policy``)."""
        return self.request(
            "PUT",
            f"/v1/initiatives/{segment(initiative_id)}/delivery-policy",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def list_items(
        self,
        *,
        project: str | None = None,
        initiative: str | None = None,
        state: str | None = None,
        open: bool | None = None,
        bucket: str | None = None,
        assignee: str | None = None,
        label: str | None = None,
        type: str | None = None,
        template: str | None = None,
        blocked: bool | None = None,
        overdue: bool | None = None,
        parent: str | None = None,
        linked_branch: str | None = None,
        q: str | None = None,
        sort: str | None = None,
        plan: str | None = None,
        milestone: str | None = None,
        responsible: str | None = None,
        accountable: str | None = None,
        due_within_days: int | None = None,
        capability: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> WorkItemPage:
        """List work items (``GET /v1/items``)."""
        return self.request(
            "GET",
            "/v1/items",
            params={
                "project": project,
                "initiative": initiative,
                "state": state,
                "open": open,
                "bucket": bucket,
                "assignee": assignee,
                "label": label,
                "type": type,
                "template": template,
                "blocked": blocked,
                "overdue": overdue,
                "parent": parent,
                "linked_branch": linked_branch,
                "q": q,
                "sort": sort,
                "plan": plan,
                "milestone": milestone,
                "responsible": responsible,
                "accountable": accountable,
                "due_within_days": due_within_days,
                "capability": capability,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_item(self, body: WorkItemCreate, *, idempotency_key: str | None = None) -> WorkItem:
        """Add a work item (``POST /v1/items``)."""
        return self.request(
            "POST",
            "/v1/items",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_item(self, item_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> WorkItem:
        """Read a work item (``GET /v1/items/{itemId}``)."""
        return self.request(
            "GET",
            f"/v1/items/{segment(item_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_item(
        self, item_id: str, body: WorkItemUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> WorkItem:
        """Change a work item against its version, with a reason for changes of scope (R23.2 to R23.4) (``PATCH /v1/items/{itemId}``)."""
        return self.request(
            "PATCH",
            f"/v1/items/{segment(item_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def transition_item(self, item_id: str, body: ItemTransition, *, idempotency_key: str | None = None) -> WorkItem:
        """Apply a state machine event: start takes the lock linked to the branch (R24.1) (``POST /v1/items/{itemId}/transitions``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}/transitions",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def delegate_item(self, item_id: str, body: ItemDelegate, *, idempotency_key: str | None = None) -> WorkItem:
        """Delegate to a teammate with a reason (R24.5) (``POST /v1/items/{itemId}:delegate``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}:delegate",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def assign_item(
        self, item_id: str, body: AssignmentChange, *, version: int | None = None, idempotency_key: str | None = None
    ) -> AssignmentResult:
        """Change who does a work item: responsible, accountable, consulted, informed (R54) (``POST /v1/items/{itemId}:assign``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}:assign",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def take_item(
        self, item_id: str, body: TakeRequestCreate | None = None, *, idempotency_key: str | None = None
    ) -> TakeResult:
        """Take a work item at once, or ask to take it (R56) (``POST /v1/items/{itemId}:take``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}:take",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def move_item(self, item_id: str, body: BoardMove, *, idempotency_key: str | None = None) -> MoveResult:
        """Move a card on the work board: column, lane and position as one change (R57.7) (``POST /v1/items/{itemId}:move``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}:move",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def renew_item_lock(self, item_id: str, *, idempotency_key: str | None = None) -> WorkItem:
        """Renew your lock of a work item (R24.2) (``POST /v1/items/{itemId}/lock:renew``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}/lock:renew",
            idempotency_key=idempotency_key,
        ).json()

    def list_item_changelog(
        self,
        item_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ChangelogEntryPage:
        """The item's changelog (journal entries of the item, newest first) (``GET /v1/items/{itemId}/changelog``)."""
        return self.request(
            "GET",
            f"/v1/items/{segment(item_id)}/changelog",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_dependencies(
        self, item_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> dict[str, object]:
        """Blockers and blocked items (``GET /v1/items/{itemId}/dependencies``)."""
        return self.request(
            "GET",
            f"/v1/items/{segment(item_id)}/dependencies",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def add_dependency(self, item_id: str, body: DependencyCreate, *, idempotency_key: str | None = None) -> Dependency:
        """Add a blocker; a cycle is refused (R25.1) (``POST /v1/items/{itemId}/dependencies``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}/dependencies",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def remove_dependency(self, item_id: str, blocker_id: str, *, idempotency_key: str | None = None) -> None:
        """Remove a blocker (``DELETE /v1/items/{itemId}/dependencies/{blockerId}``)."""
        self.request(
            "DELETE",
            f"/v1/items/{segment(item_id)}/dependencies/{segment(blocker_id)}",
            idempotency_key=idempotency_key,
        )
        return None

    def list_children(
        self,
        item_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> WorkItemPage:
        """Child items (``GET /v1/items/{itemId}/children``)."""
        return self.request(
            "GET",
            f"/v1/items/{segment(item_id)}/children",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_comments(
        self,
        item_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> CommentPage:
        """Comments, oldest first (``GET /v1/items/{itemId}/comments``)."""
        return self.request(
            "GET",
            f"/v1/items/{segment(item_id)}/comments",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_comment(self, item_id: str, body: CommentWrite, *, idempotency_key: str | None = None) -> Comment:
        """Comment, with mentions (R25.4) (``POST /v1/items/{itemId}/comments``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}/comments",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def update_comment(
        self, comment_id: str, body: CommentWrite, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Comment:
        """Edit one's own comment (``PATCH /v1/comments/{commentId}``)."""
        return self.request(
            "PATCH",
            f"/v1/comments/{segment(comment_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def delete_comment(self, comment_id: str, *, idempotency_key: str | None = None) -> None:
        """Delete one's own comment (the text is erased; the journal keeps the fact) (``DELETE /v1/comments/{commentId}``)."""
        self.request(
            "DELETE",
            f"/v1/comments/{segment(comment_id)}",
            idempotency_key=idempotency_key,
        )
        return None

    def watch_item(self, item_id: str, *, idempotency_key: str | None = None) -> None:
        """Watch an item (``PUT /v1/items/{itemId}/watchers/me``)."""
        self.request(
            "PUT",
            f"/v1/items/{segment(item_id)}/watchers/me",
            idempotency_key=idempotency_key,
        )
        return None

    def unwatch_item(self, item_id: str, *, idempotency_key: str | None = None) -> None:
        """Stop watching an item (``DELETE /v1/items/{itemId}/watchers/me``)."""
        self.request(
            "DELETE",
            f"/v1/items/{segment(item_id)}/watchers/me",
            idempotency_key=idempotency_key,
        )
        return None

    def list_labels(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> LabelPage:
        """List labels (``GET /v1/labels``)."""
        return self.request(
            "GET",
            "/v1/labels",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_label(self, body: LabelCreate, *, idempotency_key: str | None = None) -> Label:
        """Create a label (organization-wide) (``POST /v1/labels``)."""
        return self.request(
            "POST",
            "/v1/labels",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_board(
        self,
        *,
        project: str | None = None,
        initiative: str | None = None,
        plan_board: str | None = None,
        team: str | None = None,
        mine: bool | None = None,
        by: str | None = None,
        plan: str | None = None,
        milestone: str | None = None,
        type: str | None = None,
        label: str | None = None,
        priority: str | None = None,
        bucket: str | None = None,
        responsible: str | None = None,
        accountable: str | None = None,
        overdue: bool | None = None,
        due_within_days: int | None = None,
        blocked: bool | None = None,
        q: str | None = None,
        columns: str | None = None,
        show_canceled: bool | None = None,
        done_days: int | None = None,
        per_cell: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> Board:
        """A work board: columns by state, lanes, the first cards of each cell (R57, ADR 0045) (``GET /v1/board``)."""
        return self.request(
            "GET",
            "/v1/board",
            params={
                "project": project,
                "initiative": initiative,
                "plan_board": plan_board,
                "team": team,
                "mine": mine,
                "by": by,
                "plan": plan,
                "milestone": milestone,
                "type": type,
                "label": label,
                "priority": priority,
                "bucket": bucket,
                "responsible": responsible,
                "accountable": accountable,
                "overdue": overdue,
                "due_within_days": due_within_days,
                "blocked": blocked,
                "q": q,
                "columns": columns,
                "show_canceled": show_canceled,
                "done_days": done_days,
                "per_cell": per_cell,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_board_markdown(
        self,
        *,
        project: str | None = None,
        initiative: str | None = None,
        plan_board: str | None = None,
        team: str | None = None,
        mine: bool | None = None,
        by: str | None = None,
        plan: str | None = None,
        milestone: str | None = None,
        type: str | None = None,
        label: str | None = None,
        priority: str | None = None,
        bucket: str | None = None,
        responsible: str | None = None,
        accountable: str | None = None,
        overdue: bool | None = None,
        due_within_days: int | None = None,
        blocked: bool | None = None,
        q: str | None = None,
        columns: str | None = None,
        show_canceled: bool | None = None,
        done_days: int | None = None,
        per_cell: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> str:
        """A work board: columns by state, lanes, the first cards of each cell (R57, ADR 0045), as Markdown for a handoff note (``GET /v1/board``)."""
        return self.request(
            "GET",
            "/v1/board",
            params={
                "format": "markdown",
                "project": project,
                "initiative": initiative,
                "plan_board": plan_board,
                "team": team,
                "mine": mine,
                "by": by,
                "plan": plan,
                "milestone": milestone,
                "type": type,
                "label": label,
                "priority": priority,
                "bucket": bucket,
                "responsible": responsible,
                "accountable": accountable,
                "overdue": overdue,
                "due_within_days": due_within_days,
                "blocked": blocked,
                "q": q,
                "columns": columns,
                "show_canceled": show_canceled,
                "done_days": done_days,
                "per_cell": per_cell,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def list_board_cards(
        self,
        *,
        state: str,
        project: str | None = None,
        initiative: str | None = None,
        plan_board: str | None = None,
        team: str | None = None,
        mine: bool | None = None,
        by: str | None = None,
        lane: str | None = None,
        plan: str | None = None,
        milestone: str | None = None,
        type: str | None = None,
        label: str | None = None,
        priority: str | None = None,
        bucket: str | None = None,
        responsible: str | None = None,
        accountable: str | None = None,
        overdue: bool | None = None,
        due_within_days: int | None = None,
        blocked: bool | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> BoardCardPage:
        """More cards of one cell of a work board (R57.12) (``GET /v1/board/cards``)."""
        return self.request(
            "GET",
            "/v1/board/cards",
            params={
                "project": project,
                "initiative": initiative,
                "plan_board": plan_board,
                "team": team,
                "mine": mine,
                "by": by,
                "lane": lane,
                "state": state,
                "plan": plan,
                "milestone": milestone,
                "type": type,
                "label": label,
                "priority": priority,
                "bucket": bucket,
                "responsible": responsible,
                "accountable": accountable,
                "overdue": overdue,
                "due_within_days": due_within_days,
                "blocked": blocked,
                "q": q,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def put_board_limits(
        self,
        body: BoardLimitsPut,
        *,
        project: str | None = None,
        plan_board: str | None = None,
        team: str | None = None,
        idempotency_key: str | None = None,
    ) -> BoardLimits:
        """Set the WIP limits of a project's, a plan's or a team's board (R57.6) (``PUT /v1/board/limits``)."""
        return self.request(
            "PUT",
            "/v1/board/limits",
            json=body,
            idempotency_key=idempotency_key,
            params={"project": project, "plan_board": plan_board, "team": team},
        ).json()

    def list_plans(
        self,
        *,
        project: str | None = None,
        initiative: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> PlanPage:
        """List plans (``GET /v1/plans``)."""
        return self.request(
            "GET",
            "/v1/plans",
            params={
                "project": project,
                "initiative": initiative,
                "kind": kind,
                "state": state,
                "q": q,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_plan(self, body: PlanCreate, *, idempotency_key: str | None = None) -> Plan:
        """Create a plan (draft, version 1) (``POST /v1/plans``)."""
        return self.request(
            "POST",
            "/v1/plans",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_plan(
        self,
        plan_id: str,
        *,
        version: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> Plan:
        """Read a plan with its current body (``GET /v1/plans/{planId}``)."""
        return self.request(
            "GET",
            f"/v1/plans/{segment(plan_id)}",
            params={"version": version, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_plan_revisions(
        self,
        plan_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> PlanRevisionPage:
        """The plan's revisions and changelog (``GET /v1/plans/{planId}/revisions``)."""
        return self.request(
            "GET",
            f"/v1/plans/{segment(plan_id)}/revisions",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def revise_plan(
        self, plan_id: str, body: PlanRevise, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Plan:
        """Revise with a reason; a changed body returns an approved plan to draft (R26.4) (``POST /v1/plans/{planId}/revisions``)."""
        return self.request(
            "POST",
            f"/v1/plans/{segment(plan_id)}/revisions",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def get_plan_work(
        self,
        plan_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> PlanWork:
        """Who does what: every item and step of a plan with its roles and the totals (R26.10) (``GET /v1/plans/{planId}/work``)."""
        return self.request(
            "GET",
            f"/v1/plans/{segment(plan_id)}/work",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_plan_work_markdown(
        self,
        plan_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> str:
        """Who does what: every item and step of a plan with its roles and the totals (R26.10), as Markdown for a handoff note (``GET /v1/plans/{planId}/work``)."""
        return self.request(
            "GET",
            f"/v1/plans/{segment(plan_id)}/work",
            params={"format": "markdown", "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def add_plan_work(self, plan_id: str, body: PlanWorkChange, *, idempotency_key: str | None = None) -> PlanWork:
        """Add items and runs to a plan, with a reason (R26.9) (``POST /v1/plans/{planId}/work``)."""
        return self.request(
            "POST",
            f"/v1/plans/{segment(plan_id)}/work",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def remove_plan_work(self, plan_id: str, body: PlanWorkChange, *, idempotency_key: str | None = None) -> PlanWork:
        """Remove items and runs from a plan, with a reason (R26.9) (``POST /v1/plans/{planId}/work:remove``)."""
        return self.request(
            "POST",
            f"/v1/plans/{segment(plan_id)}/work:remove",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def update_plan_settings(
        self, plan_id: str, body: PlanSettingsUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Plan:
        """Change a plan's owner, open to take, default accountable or milestone (R26.8, R26.11) (``PATCH /v1/plans/{planId}/settings``)."""
        return self.request(
            "PATCH",
            f"/v1/plans/{segment(plan_id)}/settings",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def preview_distribution(
        self, plan_id: str, *, by: str, reassign_not_started: bool | None = None, min_position: int | str | None = None
    ) -> DistributionPreview:
        """Preview a distribution of a plan's work; changes nothing (R55.1 to R55.3) (``GET /v1/plans/{planId}/distribution``)."""
        return self.request(
            "GET",
            f"/v1/plans/{segment(plan_id)}/distribution",
            params={"by": by, "reassign_not_started": reassign_not_started},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def apply_distribution(
        self, plan_id: str, body: DistributionApply, *, idempotency_key: str | None = None
    ) -> DistributionResult:
        """Apply a previewed distribution exactly as previewed, with a reason (R55.4) (``POST /v1/plans/{planId}/distribution``)."""
        return self.request(
            "POST",
            f"/v1/plans/{segment(plan_id)}/distribution",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def approve_plan(self, plan_id: str, body: PlanApprove, *, idempotency_key: str | None = None) -> Plan:
        """Approve a version (``POST /v1/plans/{planId}:approve``)."""
        return self.request(
            "POST",
            f"/v1/plans/{segment(plan_id)}:approve",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def supersede_plan(self, plan_id: str, body: PlanSupersede, *, idempotency_key: str | None = None) -> Plan:
        """Supersede by another plan (``POST /v1/plans/{planId}:supersede``)."""
        return self.request(
            "POST",
            f"/v1/plans/{segment(plan_id)}:supersede",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_plan_anchors(
        self, plan_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> list[PlanAnchor]:
        """Requirement and criterion ids addressable as P-…#R4 (R26.5) (``GET /v1/plans/{planId}/anchors``)."""
        return self.request(
            "GET",
            f"/v1/plans/{segment(plan_id)}/anchors",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def verify_plan_body(
        self, plan_id: str, body: PlanBodyCheck, *, idempotency_key: str | None = None
    ) -> PlanBodyCheckResult:
        """Compare a body hash received from devkit with the recorded one (R26.6) (``POST /v1/plans/{planId}:verify-body``)."""
        return self.request(
            "POST",
            f"/v1/plans/{segment(plan_id)}:verify-body",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_sessions(
        self,
        *,
        project: str | None = None,
        member: str | None = None,
        device: str | None = None,
        live: bool | None = None,
        state: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        access_reason: str | None = None,
        min_position: int | str | None = None,
    ) -> SessionPage:
        """List sessions (``GET /v1/sessions``)."""
        return self.request(
            "GET",
            "/v1/sessions",
            params={
                "project": project,
                "member": member,
                "device": device,
                "live": live,
                "state": state,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"X-Baton-Access-Reason": access_reason, "Baton-Min-Position": text(min_position)},
        ).json()

    def start_session(
        self, body: HookEvent | SessionStartRequest, *, idempotency_key: str | None = None
    ) -> SessionStarted:
        """Start or resume a session; returns the session token once and the briefing (UC-2) (``POST /v1/sessions``)."""
        return self.request(
            "POST",
            "/v1/sessions",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_session(
        self,
        session_id: str,
        *,
        as_of: str | None = None,
        access_reason: str | None = None,
        min_position: int | str | None = None,
    ) -> Session:
        """Read a session (``GET /v1/sessions/{sessionId}``)."""
        return self.request(
            "GET",
            f"/v1/sessions/{segment(session_id)}",
            params={"as_of": as_of},
            headers={"X-Baton-Access-Reason": access_reason, "Baton-Min-Position": text(min_position)},
        ).json()

    def post_session_event(self, session_id: str, body: HookEvent, *, idempotency_key: str | None = None) -> HookAnswer:
        """Send one canonical hook event; the answer is built by the server (contracts/hooks.md) (``POST /v1/sessions/{sessionId}/events``)."""
        return self.request(
            "POST",
            f"/v1/sessions/{segment(session_id)}/events",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def heartbeat_session(
        self, session_id: str, body: Heartbeat, *, idempotency_key: str | None = None
    ) -> HeartbeatResult:
        """Renew the session's lease (every 30 s; R4.2, OQ-1) (``POST /v1/sessions/{sessionId}/heartbeat``)."""
        return self.request(
            "POST",
            f"/v1/sessions/{segment(session_id)}/heartbeat",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def end_session(self, session_id: str, body: SessionEnd, *, idempotency_key: str | None = None) -> None:
        """End a session: release its session-bound claims (UC-7) (``POST /v1/sessions/{sessionId}:end``)."""
        self.request(
            "POST",
            f"/v1/sessions/{segment(session_id)}:end",
            json=body,
            idempotency_key=idempotency_key,
        )
        return None

    def get_briefing(self, session_id: str, *, min_position: int | str | None = None) -> Briefing:
        """The session's briefing (R29.4) (``GET /v1/sessions/{sessionId}/briefing``)."""
        return self.request(
            "GET", f"/v1/sessions/{segment(session_id)}/briefing", headers={"Baton-Min-Position": text(min_position)}
        ).json()

    def start_lane(self, session_id: str, body: LaneStart, *, idempotency_key: str | None = None) -> Lane:
        """Start a lane (a sub-agent of the session, OQ-12) (``POST /v1/sessions/{sessionId}/lanes``)."""
        return self.request(
            "POST",
            f"/v1/sessions/{segment(session_id)}/lanes",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def end_lane(self, session_id: str, lane_id: str, body: LaneEnd, *, idempotency_key: str | None = None) -> Lane:
        """End a lane with its outcome (``POST /v1/sessions/{sessionId}/lanes/{laneId}:end``)."""
        return self.request(
            "POST",
            f"/v1/sessions/{segment(session_id)}/lanes/{segment(lane_id)}:end",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def post_status_block(
        self, session_id: str, body: StatusBlockPost, *, idempotency_key: str | None = None
    ) -> StatusBlock:
        """Post the latest status block (R27.3) (``POST /v1/sessions/{sessionId}/status``)."""
        return self.request(
            "POST",
            f"/v1/sessions/{segment(session_id)}/status",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_session_log(
        self,
        *,
        project: str | None = None,
        member: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> SessionLogLinePage:
        """Session log lines, newest first (R27.1) (``GET /v1/session-log``)."""
        return self.request(
            "GET",
            "/v1/session-log",
            params={
                "project": project,
                "member": member,
                "from": from_,
                "to": to,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def write_session_log_line(self, body: SessionLogWrite, *, idempotency_key: str | None = None) -> SessionLogLine:
        """Write a session line by hand (baton log, R27.5) (``POST /v1/session-log``)."""
        return self.request(
            "POST",
            "/v1/session-log",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_presence(
        self,
        *,
        project: str | None = None,
        member: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> Presence:
        """Live presence per device: sessions and the claims and locks they hold (R27.2) (``GET /v1/presence``)."""
        return self.request(
            "GET",
            "/v1/presence",
            params={"project": project, "member": member, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def replay_session(self, body: ReplayBatch, *, idempotency_key: str | None = None) -> ReplayResult:
        """Replay an outage buffer in order, idempotently (R8.11, R8.12) (``POST /v1/replay``)."""
        return self.request(
            "POST",
            "/v1/replay",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def post_git_event(self, body: GitEvent, *, idempotency_key: str | None = None) -> HookAnswer:
        """A git hook event: check foreign exclusive claims or record a commit or push (R13) (``POST /v1/git-events``)."""
        return self.request(
            "POST",
            "/v1/git-events",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_activities(
        self,
        *,
        item: str | None = None,
        session: str | None = None,
        state: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ActivityPage:
        """List activities (``GET /v1/activities``)."""
        return self.request(
            "GET",
            "/v1/activities",
            params={"item": item, "session": session, "state": state, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def start_activity(self, body: ActivityStart, *, idempotency_key: str | None = None) -> Activity:
        """Start an activity in a work item (R2.7) (``POST /v1/activities``)."""
        return self.request(
            "POST",
            "/v1/activities",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_activity(
        self, activity_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> Activity:
        """Read an activity (``GET /v1/activities/{activityId}``)."""
        return self.request(
            "GET",
            f"/v1/activities/{segment(activity_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def transition_activity(
        self, activity_id: str, body: ActivityTransition, *, idempotency_key: str | None = None
    ) -> Activity:
        """Pause, resume or end an activity (``POST /v1/activities/{activityId}/transitions``)."""
        return self.request(
            "POST",
            f"/v1/activities/{segment(activity_id)}/transitions",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_runs(
        self,
        *,
        project: str | None = None,
        session: str | None = None,
        state: str | None = None,
        owner: str | None = None,
        playbook: str | None = None,
        step: str | None = None,
        item: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> RunPage:
        """List progress runs (``GET /v1/runs``)."""
        return self.request(
            "GET",
            "/v1/runs",
            params={
                "project": project,
                "session": session,
                "state": state,
                "owner": owner,
                "playbook": playbook,
                "step": step,
                "item": item,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def start_run(self, body: RunStart, *, idempotency_key: str | None = None) -> Run:
        """Start a run (one live run per session) with its calibration (R28.1, R28.9) (``POST /v1/runs``)."""
        return self.request(
            "POST",
            "/v1/runs",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_run(self, run_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> Run:
        """Read a run with its steps (``GET /v1/runs/{runId}``)."""
        return self.request(
            "GET",
            f"/v1/runs/{segment(run_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def end_run(self, run_id: str, body: RunEnd, *, idempotency_key: str | None = None) -> Run:
        """End a run (R28.4: a reason is needed with open steps, waiting decisions or missing approvals) (``POST /v1/runs/{runId}:end``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}:end",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def carry_run(self, run_id: str, body: RunCarry, *, idempotency_key: str | None = None) -> Run:
        """Carry an orphaned run into a session (``POST /v1/runs/{runId}:carry``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}:carry",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def post_run_note(self, run_id: str, body: RunNote, *, idempotency_key: str | None = None) -> None:
        """Post a progress note (``POST /v1/runs/{runId}/notes``)."""
        self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/notes",
            json=body,
            idempotency_key=idempotency_key,
        )
        return None

    def add_steps(self, run_id: str, body: StepsAdd, *, idempotency_key: str | None = None) -> list[Step]:
        """Add steps (``POST /v1/runs/{runId}/steps``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/steps",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def update_step(
        self,
        run_id: str,
        step_id: str,
        body: StepUpdate,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> Step:
        """Change a step (assignee, scope, estimate) (``PATCH /v1/runs/{runId}/steps/{stepId}``)."""
        return self.request(
            "PATCH",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def transition_step(
        self, run_id: str, step_id: str, body: StepTransition, *, idempotency_key: str | None = None
    ) -> Step:
        """Start, block, close with evidence, skip, reopen a step (R28.2 to R28.5) (``POST /v1/runs/{runId}/steps/{stepId}/transitions``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}/transitions",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def approve_step(
        self, run_id: str, step_id: str, body: ApprovalCreate, *, idempotency_key: str | None = None
    ) -> Approval:
        """Approve a step against named evidence (``POST /v1/runs/{runId}/steps/{stepId}:approve``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}:approve",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def assign_step(
        self,
        run_id: str,
        step_id: str,
        body: AssignmentChange,
        *,
        version: int | None = None,
        idempotency_key: str | None = None,
    ) -> AssignmentResult:
        """Change who does a run step: responsible, accountable, consulted, informed (R54, R28.10 to R28.12) (``POST /v1/runs/{runId}/steps/{stepId}:assign``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}:assign",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def take_step(
        self, run_id: str, step_id: str, body: TakeRequestCreate | None = None, *, idempotency_key: str | None = None
    ) -> TakeResult:
        """Take a run step at once, or ask to take it (R56) (``POST /v1/runs/{runId}/steps/{stepId}:take``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}:take",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_run_messages(
        self,
        run_id: str,
        *,
        unacknowledged: bool | None = None,
        to_lane: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> RunMessagePage:
        """Messages of a run (``GET /v1/runs/{runId}/messages``)."""
        return self.request(
            "GET",
            f"/v1/runs/{segment(run_id)}/messages",
            params={
                "unacknowledged": unacknowledged,
                "to_lane": to_lane,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def send_run_message(self, run_id: str, body: RunMessageSend, *, idempotency_key: str | None = None) -> RunMessage:
        """Send a message between run members (R28.8) (``POST /v1/runs/{runId}/messages``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/messages",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def ack_run_message(self, message_id: str, *, idempotency_key: str | None = None) -> RunMessage:
        """Acknowledge a run message (``POST /v1/messages/{messageId}:ack``)."""
        return self.request(
            "POST",
            f"/v1/messages/{segment(message_id)}:ack",
            idempotency_key=idempotency_key,
        ).json()

    def get_calibration(self, *, project: str | None = None, kind_of_work: str | None = None) -> Calibration:
        """Median actual-to-estimate ratio of the last 20 runs (R28.9) (``GET /v1/calibration``)."""
        return self.request("GET", "/v1/calibration", params={"project": project, "kind_of_work": kind_of_work}).json()

    def list_decisions(
        self,
        *,
        project: str | None = None,
        run: str | None = None,
        state: str | None = None,
        addressee: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> DecisionPage:
        """List decisions (``GET /v1/decisions``)."""
        return self.request(
            "GET",
            "/v1/decisions",
            params={
                "project": project,
                "run": run,
                "state": state,
                "addressee": addressee,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_decision(self, body: DecisionCreate, *, idempotency_key: str | None = None) -> Decision:
        """Open a decision; auto mode takes the recommendation at once (R28.7) (``POST /v1/decisions``)."""
        return self.request(
            "POST",
            "/v1/decisions",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_decision(
        self, decision_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> Decision:
        """Read a decision (``GET /v1/decisions/{decisionId}``)."""
        return self.request(
            "GET",
            f"/v1/decisions/{segment(decision_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def decide(
        self, decision_id: str, body: Decide, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Decision:
        """Take or change a decision (a guided one only by its person: R37.7) (``POST /v1/decisions/{decisionId}:decide``)."""
        return self.request(
            "POST",
            f"/v1/decisions/{segment(decision_id)}:decide",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def withdraw_decision(self, decision_id: str, body: Withdraw, *, idempotency_key: str | None = None) -> Decision:
        """Withdraw a decision that no longer applies (``POST /v1/decisions/{decisionId}:withdraw``)."""
        return self.request(
            "POST",
            f"/v1/decisions/{segment(decision_id)}:withdraw",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_claims(
        self,
        *,
        project: str | None = None,
        source: str | None = None,
        state: str | None = None,
        live: bool | None = None,
        holder: str | None = None,
        kind: str | None = None,
        covers: str | None = None,
        overlaps: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ClaimPage:
        """List claims (``GET /v1/claims``)."""
        return self.request(
            "GET",
            "/v1/claims",
            params={
                "project": project,
                "source": source,
                "state": state,
                "live": live,
                "holder": holder,
                "kind": kind,
                "covers": covers,
                "overlaps": overlaps,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_claim(self, body: ClaimRequest, *, idempotency_key: str | None = None) -> ClaimOutcome:
        """Request a claim: granted, renewed, covered, upgraded, waiting or denied (UC-4, P1) (``POST /v1/claims``)."""
        return self.request(
            "POST",
            "/v1/claims",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_claim(self, claim_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> Claim:
        """Read a claim (``GET /v1/claims/{claimId}``)."""
        return self.request(
            "GET",
            f"/v1/claims/{segment(claim_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_claim_queue(
        self, claim_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> list[Claim]:
        """The waiting requests that overlap a claim, in order (``GET /v1/claims/{claimId}/queue``)."""
        return self.request(
            "GET",
            f"/v1/claims/{segment(claim_id)}/queue",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def renew_claim(self, claim_id: str, body: ClaimTokenBody, *, idempotency_key: str | None = None) -> Claim:
        """Renew explicitly with the current token (R4.8) (``POST /v1/claims/{claimId}:renew``)."""
        return self.request(
            "POST",
            f"/v1/claims/{segment(claim_id)}:renew",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def release_claim(self, claim_id: str, body: ClaimTokenBody, *, idempotency_key: str | None = None) -> Claim:
        """Release with the current token; waiters are granted (P3) (``POST /v1/claims/{claimId}:release``)."""
        return self.request(
            "POST",
            f"/v1/claims/{segment(claim_id)}:release",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def withdraw_claim(
        self, claim_id: str, body: WithdrawNote | None = None, *, idempotency_key: str | None = None
    ) -> Claim:
        """Withdraw a waiting request (P5) (``POST /v1/claims/{claimId}:withdraw``)."""
        return self.request(
            "POST",
            f"/v1/claims/{segment(claim_id)}:withdraw",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def break_claim(self, claim_id: str, body: ClaimBreak, *, idempotency_key: str | None = None) -> Claim:
        """Break another holder's claim with a reason (R7.7, P9) (``POST /v1/claims/{claimId}:break``)."""
        return self.request(
            "POST",
            f"/v1/claims/{segment(claim_id)}:break",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def check_paths(self, body: CheckRequest, *, idempotency_key: str | None = None) -> CheckResult:
        """Check paths or resources against live claims without claiming, or with auto_claim (P2, baton who) (``POST /v1/checks``)."""
        return self.request(
            "POST",
            "/v1/checks",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_results(
        self,
        *,
        project: str | None = None,
        item: str | None = None,
        activity: str | None = None,
        kind: str | None = None,
        state: str | None = None,
        unattributed: bool | None = None,
        sha: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ResultPage:
        """List results (``GET /v1/results``)."""
        return self.request(
            "GET",
            "/v1/results",
            params={
                "project": project,
                "item": item,
                "activity": activity,
                "kind": kind,
                "state": state,
                "unattributed": unattributed,
                "sha": sha,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def record_result(self, body: ResultCreate, *, idempotency_key: str | None = None) -> Result:
        """Record a result; observed or reported by its source (R33) (``POST /v1/results``)."""
        return self.request(
            "POST",
            "/v1/results",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_result(self, result_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> Result:
        """Read a result with its checks and approvals (``GET /v1/results/{resultId}``)."""
        return self.request(
            "GET",
            f"/v1/results/{segment(result_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def record_check(self, result_id: str, body: CheckCreate, *, idempotency_key: str | None = None) -> ResultCheck:
        """Attach a check: command (safe words), outcome, output digest (R33.3, R33.7) (``POST /v1/results/{resultId}/checks``)."""
        return self.request(
            "POST",
            f"/v1/results/{segment(result_id)}/checks",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def approve_result(self, result_id: str, body: ApprovalCreate, *, idempotency_key: str | None = None) -> Approval:
        """Approve against named evidence (R33.6) (``POST /v1/results/{resultId}:approve``)."""
        return self.request(
            "POST",
            f"/v1/results/{segment(result_id)}:approve",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def reject_result(self, result_id: str, body: ApprovalCreate, *, idempotency_key: str | None = None) -> Approval:
        """Reject with a reason (``POST /v1/results/{resultId}:reject``)."""
        return self.request(
            "POST",
            f"/v1/results/{segment(result_id)}:reject",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def walk_trace(
        self,
        *,
        node: str,
        direction: str | None = None,
        hops: int | None = None,
        relation: Sequence[str] | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> TracePage:
        """Walk the trace graph from a node, up, down or both, 1 to 5 hops, paged (R34.2 to R34.4) (``GET /v1/trace``)."""
        return self.request(
            "GET",
            "/v1/trace",
            params={
                "node": node,
                "direction": direction,
                "hops": hops,
                "relation": relation,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_trace_link(self, body: TraceLinkCreate, *, idempotency_key: str | None = None) -> TraceEdge:
        """Add an explicit link (an item implements a requirement, a result derives from another) (``POST /v1/trace/links``)."""
        return self.request(
            "POST",
            "/v1/trace/links",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def accounting_time(
        self,
        *,
        scope: str,
        id: str,
        group_by: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        tz: str | None = None,
    ) -> AccountingTime:
        """Active time of a scope, grouped (``GET /v1/accounting/time``)."""
        return self.request(
            "GET",
            "/v1/accounting/time",
            params={"scope": scope, "id": id, "group_by": group_by, "from": from_, "to": to, "tz": tz},
        ).json()

    def accounting_estimates(
        self,
        *,
        project: str | None = None,
        run: str | None = None,
        kind_of_work: str | None = None,
        from_: str | None = None,
        to: str | None = None,
    ) -> EstimatesReport:
        """Estimates against actuals per step, run, item and kind of work (``GET /v1/accounting/estimates``)."""
        return self.request(
            "GET",
            "/v1/accounting/estimates",
            params={"project": project, "run": run, "kind_of_work": kind_of_work, "from": from_, "to": to},
        ).json()

    def accounting_export(
        self, *, scope: str, id: str, from_: str | None = None, to: str | None = None
    ) -> dict[str, object]:
        """Export time and estimates as JSON for a period and scope (R36.6; CSV next release) (``GET /v1/accounting/export``)."""
        return self.request(
            "GET", "/v1/accounting/export", params={"scope": scope, "id": id, "from": from_, "to": to}
        ).json()

    def list_handoffs(
        self,
        *,
        project: str | None = None,
        direction: str | None = None,
        state: str | None = None,
        pending: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> HandoffPage:
        """List handoffs sent or received (``GET /v1/handoffs``)."""
        return self.request(
            "GET",
            "/v1/handoffs",
            params={
                "project": project,
                "direction": direction,
                "state": state,
                "pending": pending,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_handoff(self, body: HandoffCreate, *, idempotency_key: str | None = None) -> Handoff:
        """Propose a handoff; carried claims follow its window (R35.5) (``POST /v1/handoffs``)."""
        return self.request(
            "POST",
            "/v1/handoffs",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_handoff(
        self,
        handoff_id: str,
        *,
        as_of: str | None = None,
        access_reason: str | None = None,
        min_position: int | str | None = None,
    ) -> Handoff:
        """Read a handoff (``GET /v1/handoffs/{handoffId}``)."""
        return self.request(
            "GET",
            f"/v1/handoffs/{segment(handoff_id)}",
            params={"as_of": as_of},
            headers={"X-Baton-Access-Reason": access_reason, "Baton-Min-Position": text(min_position)},
        ).json()

    def acknowledge_handoff(self, handoff_id: str, *, idempotency_key: str | None = None) -> Handoff:
        """Mark it seen (``POST /v1/handoffs/{handoffId}:acknowledge``)."""
        return self.request(
            "POST",
            f"/v1/handoffs/{segment(handoff_id)}:acknowledge",
            idempotency_key=idempotency_key,
        ).json()

    def accept_handoff(self, handoff_id: str, body: HandoffAccept, *, idempotency_key: str | None = None) -> Handoff:
        """Accept: claims transfer with new tokens, or park for the receiver; items and runs change owner (R35.6) (``POST /v1/handoffs/{handoffId}:accept``)."""
        return self.request(
            "POST",
            f"/v1/handoffs/{segment(handoff_id)}:accept",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def decline_handoff(self, handoff_id: str, body: HandoffDecline, *, idempotency_key: str | None = None) -> Handoff:
        """Decline with a reason; claims go back or are released (R35.7) (``POST /v1/handoffs/{handoffId}:decline``)."""
        return self.request(
            "POST",
            f"/v1/handoffs/{segment(handoff_id)}:decline",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def withdraw_handoff(
        self, handoff_id: str, body: WithdrawNote | None = None, *, idempotency_key: str | None = None
    ) -> Handoff:
        """Withdraw a pending handoff (OQ-9) (``POST /v1/handoffs/{handoffId}:withdraw``)."""
        return self.request(
            "POST",
            f"/v1/handoffs/{segment(handoff_id)}:withdraw",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def dismiss_handoff(self, handoff_id: str, *, idempotency_key: str | None = None) -> None:
        """Remove an accepted handoff from the receiver's briefing (R35.8) (``POST /v1/handoffs/{handoffId}:dismiss``)."""
        self.request(
            "POST",
            f"/v1/handoffs/{segment(handoff_id)}:dismiss",
            idempotency_key=idempotency_key,
        )
        return None

    def list_requests(
        self,
        *,
        direction: str | None = None,
        state: str | None = None,
        project: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> RequestPage:
        """List requests sent or received (``GET /v1/requests``)."""
        return self.request(
            "GET",
            "/v1/requests",
            params={
                "direction": direction,
                "state": state,
                "project": project,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_request(self, body: RequestCreate, *, idempotency_key: str | None = None) -> Request:
        """Ask a member, team or agent (R37.2) (``POST /v1/requests``)."""
        return self.request(
            "POST",
            "/v1/requests",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_request(
        self, request_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> Request:
        """Read a request (``GET /v1/requests/{requestId}``)."""
        return self.request(
            "GET",
            f"/v1/requests/{segment(request_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def answer_request(self, request_id: str, body: RequestAnswer, *, idempotency_key: str | None = None) -> Request:
        """Answer a request (an approval request only by its person: R37.7) (``POST /v1/requests/{requestId}:answer``)."""
        return self.request(
            "POST",
            f"/v1/requests/{segment(request_id)}:answer",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def decline_request(self, request_id: str, body: RequestDecline, *, idempotency_key: str | None = None) -> Request:
        """Decline a request (``POST /v1/requests/{requestId}:decline``)."""
        return self.request(
            "POST",
            f"/v1/requests/{segment(request_id)}:decline",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def withdraw_request(
        self, request_id: str, body: WithdrawNote | None = None, *, idempotency_key: str | None = None
    ) -> Request:
        """Withdraw a request (``POST /v1/requests/{requestId}:withdraw``)."""
        return self.request(
            "POST",
            f"/v1/requests/{segment(request_id)}:withdraw",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_inbox(
        self,
        *,
        done: bool | None = None,
        kind: str | None = None,
        project: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> InboxItemPage:
        """The caller's inbox, open items first (``GET /v1/inbox``)."""
        return self.request(
            "GET",
            "/v1/inbox",
            params={"done": done, "kind": kind, "project": project, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def mark_inbox_done(self, inbox_item_id: str, *, idempotency_key: str | None = None) -> None:
        """Mark an inbox item done (``POST /v1/inbox/{inboxItemId}:done``)."""
        self.request(
            "POST",
            f"/v1/inbox/{segment(inbox_item_id)}:done",
            idempotency_key=idempotency_key,
        )
        return None

    def take_inbox_item(
        self, inbox_item_id: str, body: TakeInboxItem | None = None, *, idempotency_key: str | None = None
    ) -> InboxItem:
        """Take a team assignment; the other members see it taken (R37.1) (``POST /v1/inbox/{inboxItemId}:take``)."""
        return self.request(
            "POST",
            f"/v1/inbox/{segment(inbox_item_id)}:take",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_assignments(
        self,
        *,
        holder: str | None = None,
        role: str | None = None,
        project: str | None = None,
        plan: str | None = None,
        open: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> WorkUnitPage:
        """The items and steps someone holds a role on: My work for people and agents (R26.10, R57.1) (``GET /v1/assignments``)."""
        return self.request(
            "GET",
            "/v1/assignments",
            params={
                "holder": holder,
                "role": role,
                "project": project,
                "plan": plan,
                "open": open,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_lessons(
        self,
        *,
        project: str | None = None,
        status: str | None = None,
        scope: str | None = None,
        q: str | None = None,
        shared: bool | None = None,
        recorded_by: str | None = None,
        recorded_trust: str | None = None,
        kind: str | None = None,
        severity: str | None = None,
        agent: str | None = None,
        imported: bool | None = None,
        from_: str | None = None,
        to: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> LessonPage:
        """List lessons (``GET /v1/lessons``)."""
        return self.request(
            "GET",
            "/v1/lessons",
            params={
                "project": project,
                "status": status,
                "scope": scope,
                "q": q,
                "shared": shared,
                "recorded_by": recorded_by,
                "recorded_trust": recorded_trust,
                "kind": kind,
                "severity": severity,
                "agent": agent,
                "imported": imported,
                "from": from_,
                "to": to,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_lesson(self, body: LessonCreate, *, idempotency_key: str | None = None) -> Lesson:
        """Record a lesson (``POST /v1/lessons``)."""
        return self.request(
            "POST",
            "/v1/lessons",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_lesson(self, lesson_id: str, *, as_of: str | None = None, min_position: int | str | None = None) -> Lesson:
        """Read a lesson (``GET /v1/lessons/{lessonId}``)."""
        return self.request(
            "GET",
            f"/v1/lessons/{segment(lesson_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_lesson(
        self, lesson_id: str, body: LessonUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Lesson:
        """Change a lesson (anchors, prevention, status) (``PATCH /v1/lessons/{lessonId}``)."""
        return self.request(
            "PATCH",
            f"/v1/lessons/{segment(lesson_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def recur_lesson(self, lesson_id: str, body: LessonRecur, *, idempotency_key: str | None = None) -> Lesson:
        """Count a repeat with its evidence (R29.2) (``POST /v1/lessons/{lessonId}:recur``)."""
        return self.request(
            "POST",
            f"/v1/lessons/{segment(lesson_id)}:recur",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def supersede_lesson(self, lesson_id: str, body: LessonSupersede, *, idempotency_key: str | None = None) -> Lesson:
        """Supersede a lesson by another (``POST /v1/lessons/{lessonId}:supersede``)."""
        return self.request(
            "POST",
            f"/v1/lessons/{segment(lesson_id)}:supersede",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def retire_lesson(self, lesson_id: str, body: LessonRetire, *, idempotency_key: str | None = None) -> Lesson:
        """Retire a lesson (``POST /v1/lessons/{lessonId}:retire``)."""
        return self.request(
            "POST",
            f"/v1/lessons/{segment(lesson_id)}:retire",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def confirm_lesson(
        self, lesson_id: str, body: Mapping[str, object], *, idempotency_key: str | None = None
    ) -> Lesson:
        """Confirm an agent-written lesson so it reaches other members' sessions (D47) (``POST /v1/lessons/{lessonId}:confirm``)."""
        return self.request(
            "POST",
            f"/v1/lessons/{segment(lesson_id)}:confirm",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def confirm_lessons(self, body: LessonsConfirm, *, idempotency_key: str | None = None) -> LessonsConfirmed:
        """Confirm a counted set of a project's lessons at once (D47, D62) (``POST /v1/lessons:confirm``)."""
        return self.request(
            "POST",
            "/v1/lessons:confirm",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def merge_lessons(self, body: LessonMerge, *, idempotency_key: str | None = None) -> Lesson:
        """Merge duplicates: recur on the kept one, supersede the others (``POST /v1/lessons:merge``)."""
        return self.request(
            "POST",
            "/v1/lessons:merge",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def recall_lessons(self, body: RecallRequest, *, idempotency_key: str | None = None) -> RecallResult:
        """Lessons whose anchors match files, commands, errors or kind of work; each recall is journaled (``POST /v1/lessons:recall``)."""
        return self.request(
            "POST",
            "/v1/lessons:recall",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_journal_entries(
        self,
        *,
        project: str | None = None,
        chain: str | None = None,
        item: str | None = None,
        member: str | None = None,
        agent: str | None = None,
        device: str | None = None,
        session: str | None = None,
        path: str | None = None,
        source: str | None = None,
        result: str | None = None,
        type: str | None = None,
        trust: str | None = None,
        from_: str | None = None,
        to: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        access_reason: str | None = None,
        min_position: int | str | None = None,
    ) -> JournalEntryPage:
        """Query entries, newest first, by any combination (R9.6) (``GET /v1/journal/entries``)."""
        return self.request(
            "GET",
            "/v1/journal/entries",
            params={
                "project": project,
                "chain": chain,
                "item": item,
                "member": member,
                "agent": agent,
                "device": device,
                "session": session,
                "path": path,
                "source": source,
                "result": result,
                "type": type,
                "trust": trust,
                "from": from_,
                "to": to,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"X-Baton-Access-Reason": access_reason, "Baton-Min-Position": text(min_position)},
        ).json()

    def get_journal_entry(
        self, entry_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> JournalEntry:
        """Read one entry (``GET /v1/journal/entries/{entryId}``)."""
        return self.request(
            "GET",
            f"/v1/journal/entries/{segment(entry_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_chains(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ChainPage:
        """Chains with their heads and latest checkpoints (``GET /v1/journal/chains``)."""
        return self.request(
            "GET",
            "/v1/journal/chains",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_checkpoints(
        self,
        chain_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> CheckpointPage:
        """Checkpoints of a chain (``GET /v1/journal/chains/{chainId}/checkpoints``)."""
        return self.request(
            "GET",
            f"/v1/journal/chains/{segment(chain_id)}/checkpoints",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def verify_journal(self, body: VerificationRequest, *, idempotency_key: str | None = None) -> VerificationResult:
        """Verify a chain (R9.4) (``POST /v1/journal/verifications``)."""
        return self.request(
            "POST",
            "/v1/journal/verifications",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def search(
        self,
        *,
        q: str,
        kinds: str | None = None,
        project: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> SearchHitPage:
        """Search what the reader may see (``GET /v1/search``)."""
        return self.request(
            "GET", "/v1/search", params={"q": q, "kinds": kinds, "project": project, "cursor": cursor, "limit": limit}
        ).json()

    def report_who(
        self,
        *,
        project: str | None = None,
        team: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> WhoReport:
        """Every live session with member, agent, device, project, place (a source and a part), step and claims (R31.1) (``GET /v1/reports/who``)."""
        return self.request(
            "GET",
            "/v1/reports/who",
            params={"project": project, "team": team, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def report_who_markdown(
        self,
        *,
        project: str | None = None,
        team: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> str:
        """Every live session with member, agent, device, project, place (a source and a part), step and claims (R31.1), as Markdown for a handoff note (``GET /v1/reports/who``)."""
        return self.request(
            "GET",
            "/v1/reports/who",
            params={"format": "markdown", "project": project, "team": team, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def report_team(self, *, team: str, as_of: str | None = None, min_position: int | str | None = None) -> TeamView:
        """Team view: each person with their agents, availability, capacity, load and work now (R31.6) (``GET /v1/reports/team``)."""
        return self.request(
            "GET",
            "/v1/reports/team",
            params={"team": team, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def report_team_markdown(
        self, *, team: str, as_of: str | None = None, min_position: int | str | None = None
    ) -> str:
        """Team view: each person with their agents, availability, capacity, load and work now (R31.6), as Markdown for a handoff note (``GET /v1/reports/team``)."""
        return self.request(
            "GET",
            "/v1/reports/team",
            params={"format": "markdown", "team": team, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def report_project_overview(
        self, *, project: str, as_of: str | None = None, min_position: int | str | None = None
    ) -> ProjectOverview:
        """The project overview a lead reads (R31.7, R58.9) (``GET /v1/reports/project-overview``)."""
        return self.request(
            "GET",
            "/v1/reports/project-overview",
            params={"project": project, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def report_project_overview_markdown(
        self, *, project: str, as_of: str | None = None, min_position: int | str | None = None
    ) -> str:
        """The project overview a lead reads (R31.7, R58.9), as Markdown for a handoff note (``GET /v1/reports/project-overview``)."""
        return self.request(
            "GET",
            "/v1/reports/project-overview",
            params={"format": "markdown", "project": project, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def report_standup(
        self,
        *,
        since: str,
        project: str | None = None,
        member: str | None = None,
        tz: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> StandupReport:
        """What happened since a time, per member or project (R31.2) (``GET /v1/reports/standup``)."""
        return self.request(
            "GET",
            "/v1/reports/standup",
            params={"since": since, "project": project, "member": member, "tz": tz, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def report_standup_markdown(
        self,
        *,
        since: str,
        project: str | None = None,
        member: str | None = None,
        tz: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> str:
        """What happened since a time, per member or project (R31.2), as Markdown for a handoff note (``GET /v1/reports/standup``)."""
        return self.request(
            "GET",
            "/v1/reports/standup",
            params={
                "format": "markdown",
                "since": since,
                "project": project,
                "member": member,
                "tz": tz,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def report_project(
        self,
        *,
        days: int,
        project: str | None = None,
        initiative: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> ProjectReport:
        """Report over N days for a project or initiative (R31.3) (``GET /v1/reports/project``)."""
        return self.request(
            "GET",
            "/v1/reports/project",
            params={"project": project, "initiative": initiative, "days": days, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def report_project_markdown(
        self,
        *,
        days: int,
        project: str | None = None,
        initiative: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> str:
        """Report over N days for a project or initiative (R31.3), as Markdown for a handoff note (``GET /v1/reports/project``)."""
        return self.request(
            "GET",
            "/v1/reports/project",
            params={"format": "markdown", "project": project, "initiative": initiative, "days": days, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def report_overview(self, *, as_of: str | None = None, min_position: int | str | None = None) -> OverviewReport:
        """Every project the reader can see with status, priority, Now count, latest status and last session (R31.4) (``GET /v1/reports/overview``)."""
        return self.request(
            "GET", "/v1/reports/overview", params={"as_of": as_of}, headers={"Baton-Min-Position": text(min_position)}
        ).json()

    def report_overview_markdown(self, *, as_of: str | None = None, min_position: int | str | None = None) -> str:
        """Every project the reader can see with status, priority, Now count, latest status and last session (R31.4), as Markdown for a handoff note (``GET /v1/reports/overview``)."""
        return self.request(
            "GET",
            "/v1/reports/overview",
            params={"format": "markdown", "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).text

    def list_imports(
        self, *, cursor: str | None = None, limit: int | None = None, min_position: int | str | None = None
    ) -> ImportPage:
        """List imports (``GET /v1/imports``)."""
        return self.request(
            "GET",
            "/v1/imports",
            params={"cursor": cursor, "limit": limit},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_import(self, body: ImportCreate, *, idempotency_key: str | None = None) -> Import:
        """Open an import (or a dry run) with its identity map (``POST /v1/imports``)."""
        return self.request(
            "POST",
            "/v1/imports",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_import(self, import_id: str, *, min_position: int | str | None = None) -> Import:
        """Read an import and its report (``GET /v1/imports/{importId}``)."""
        return self.request(
            "GET", f"/v1/imports/{segment(import_id)}", headers={"Baton-Min-Position": text(min_position)}
        ).json()

    def update_import(
        self, import_id: str, body: ImportUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> Import:
        """Change an open import's identity map, so a resumed import maps the machines it found since (``PATCH /v1/imports/{importId}``)."""
        return self.request(
            "PATCH",
            f"/v1/imports/{segment(import_id)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def import_batch(self, import_id: str, body: ImportBatch, *, idempotency_key: str | None = None) -> ImportReport:
        """Send up to 500 records; each applies once by source id and version (R32.5) (``POST /v1/imports/{importId}/batches``)."""
        return self.request(
            "POST",
            f"/v1/imports/{segment(import_id)}/batches",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def complete_import(self, import_id: str, *, idempotency_key: str | None = None) -> Import:
        """Close the import and return its report (``POST /v1/imports/{importId}:complete``)."""
        return self.request(
            "POST",
            f"/v1/imports/{segment(import_id)}:complete",
            idempotency_key=idempotency_key,
        ).json()

    def abandon_import(self, import_id: str, *, idempotency_key: str | None = None) -> Import:
        """End an open import that will not complete; its report stays (``POST /v1/imports/{importId}:abandon``)."""
        return self.request(
            "POST",
            f"/v1/imports/{segment(import_id)}:abandon",
            idempotency_key=idempotency_key,
        ).json()

    def list_data_requests(
        self,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> DataRequestPage:
        """List data requests (own; admins and auditors, as the person: all) (``GET /v1/data-requests``)."""
        return self.request(
            "GET",
            "/v1/data-requests",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_data_request(self, body: DataRequestCreate, *, idempotency_key: str | None = None) -> DataRequest:
        """Request an export or an erasure (``POST /v1/data-requests``)."""
        return self.request(
            "POST",
            "/v1/data-requests",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_data_request(
        self, data_request_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> DataRequest:
        """Read a data request (``GET /v1/data-requests/{dataRequestId}``)."""
        return self.request(
            "GET",
            f"/v1/data-requests/{segment(data_request_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def approve_data_request(
        self, data_request_id: str, body: Mapping[str, object], *, idempotency_key: str | None = None
    ) -> DataRequest:
        """Approve an erasure (or refuse with a reason) (``POST /v1/data-requests/{dataRequestId}:approve``)."""
        return self.request(
            "POST",
            f"/v1/data-requests/{segment(data_request_id)}:approve",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def create_data_request_link(self, data_request_id: str, *, idempotency_key: str | None = None) -> DataRequestLink:
        """Get a one-time download link for a completed export (D55) (``POST /v1/data-requests/{dataRequestId}:link``)."""
        return self.request(
            "POST",
            f"/v1/data-requests/{segment(data_request_id)}:link",
            idempotency_key=idempotency_key,
        ).json()

    def download_data_request_artifact(self, data_request_id: str, *, ref: str) -> MemberDataExport:
        """Download a completed export once (article 15 and 20; D55) (``GET /v1/data-requests/{dataRequestId}/artifact``)."""
        return self.request("GET", f"/v1/data-requests/{segment(data_request_id)}/artifact", params={"ref": ref}).json()

    def list_schemas(
        self,
        *,
        kind: str | None = None,
        namespace: str | None = None,
        name: str | None = None,
        project: str | None = None,
        latest: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> SchemaVersionPage:
        """List the registry's documents, one row per version (R48.3) (``GET /v1/schemas``)."""
        return self.request(
            "GET",
            "/v1/schemas",
            params={
                "kind": kind,
                "namespace": namespace,
                "name": name,
                "project": project,
                "latest": latest,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_schema_versions(
        self,
        kind: str,
        name: str,
        *,
        namespace: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> SchemaVersionPage:
        """List the versions of one registry name (``GET /v1/schemas/{kind}/{name}/versions``)."""
        return self.request(
            "GET",
            f"/v1/schemas/{segment(kind)}/{segment(name)}/versions",
            params={"namespace": namespace, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def publish_schema_version(
        self, kind: str, name: str, body: SchemaPublish, *, idempotency_key: str | None = None
    ) -> SchemaVersion:
        """Publish the next version of an organization definition (R48.3, ADR 0033) (``POST /v1/schemas/{kind}/{name}/versions``)."""
        return self.request(
            "POST",
            f"/v1/schemas/{segment(kind)}/{segment(name)}/versions",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_schema_version(
        self,
        kind: str,
        name: str,
        version: str,
        *,
        namespace: str | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> SchemaVersion:
        """Read one registry version; application/schema+json returns the document alone (``GET /v1/schemas/{kind}/{name}/versions/{version}``)."""
        return self.request(
            "GET",
            f"/v1/schemas/{segment(kind)}/{segment(name)}/versions/{segment(version)}",
            params={"namespace": namespace, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def withdraw_schema_version(
        self, kind: str, name: str, version: str, body: SchemaWithdraw, *, idempotency_key: str | None = None
    ) -> SchemaVersion:
        """Withdraw a wrong version in favor of a fixed one (R48.4, D82) (``POST /v1/schemas/{kind}/{name}/versions/{version}:withdraw``)."""
        return self.request(
            "POST",
            f"/v1/schemas/{segment(kind)}/{segment(name)}/versions/{segment(version)}:withdraw",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def validate_against_schema(
        self, body: SchemaValidation, *, idempotency_key: str | None = None
    ) -> SchemaValidationResult:
        """Validate an instance against an exact registry version, without writing (R48.2) (``POST /v1/schemas:validate``)."""
        return self.request(
            "POST",
            "/v1/schemas:validate",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_item_types(
        self, *, hidden: bool | None = None, as_of: str | None = None, min_position: int | str | None = None
    ) -> list[ItemType]:
        """List the organization's work item types with their current template versions (R41.1) (``GET /v1/item-types``)."""
        return self.request(
            "GET",
            "/v1/item-types",
            params={"hidden": hidden, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def create_item_type(self, body: ItemTypeCreate, *, idempotency_key: str | None = None) -> ItemType:
        """Create a work item type with its first template version (R41.1, R41.5) (``POST /v1/item-types``)."""
        return self.request(
            "POST",
            "/v1/item-types",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_item_type(
        self, type_key: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> ItemType:
        """Read a work item type and its current template (``GET /v1/item-types/{typeKey}``)."""
        return self.request(
            "GET",
            f"/v1/item-types/{segment(type_key)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def update_item_type(
        self, type_key: str, body: ItemTypeUpdate, *, version: int | None = None, idempotency_key: str | None = None
    ) -> ItemType:
        """Rename or hide a type, or publish a new template version (R41.5) (``PATCH /v1/item-types/{typeKey}``)."""
        return self.request(
            "PATCH",
            f"/v1/item-types/{segment(type_key)}",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def move_item_template(
        self, item_id: str, body: ItemTemplateMove, *, version: int | None = None, idempotency_key: str | None = None
    ) -> WorkItem:
        """Move an item onto a newer template version of its type, with a reason (R41.5) (``POST /v1/items/{itemId}:move-template``)."""
        return self.request(
            "POST",
            f"/v1/items/{segment(item_id)}:move-template",
            json=body,
            idempotency_key=idempotency_key,
            headers={"If-Match": etag(version)},
        ).json()

    def list_playbooks(
        self,
        *,
        item_type: str | None = None,
        project: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> PlaybookPage:
        """List the playbooks a member may start, newest version of each (R45) (``GET /v1/playbooks``)."""
        return self.request(
            "GET",
            "/v1/playbooks",
            params={"item_type": item_type, "project": project, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def get_playbook(
        self,
        namespace: str,
        name: str,
        *,
        version: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> Playbook:
        """Read a playbook version with its steps (the newest unless version is given) (``GET /v1/playbooks/{namespace}/{name}``)."""
        return self.request(
            "GET",
            f"/v1/playbooks/{segment(namespace)}/{segment(name)}",
            params={"version": version, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def start_playbook_run(
        self, namespace: str, name: str, body: PlaybookStart, *, idempotency_key: str | None = None
    ) -> Run:
        """Start a playbook as a progress run pinned to one version (R45.2, R49.2) (``POST /v1/playbooks/{namespace}/{name}:start``)."""
        return self.request(
            "POST",
            f"/v1/playbooks/{segment(namespace)}/{segment(name)}:start",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_step_checkpoints(
        self,
        run_id: str,
        step_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> StepCheckpointPage:
        """List a step's checkpoints, newest first (``GET /v1/runs/{runId}/steps/{stepId}/checkpoints``)."""
        return self.request(
            "GET",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}/checkpoints",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def post_checkpoint(
        self, run_id: str, step_id: str, body: CheckpointCreate, *, idempotency_key: str | None = None
    ) -> StepCheckpoint:
        """Record a checkpoint of a running step with a resume note (R52.7) (``POST /v1/runs/{runId}/steps/{stepId}/checkpoints``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}/checkpoints",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def resume_step(self, run_id: str, step_id: str, body: StepResume, *, idempotency_key: str | None = None) -> Step:
        """Resume an unverified step from its last checkpoint in the assignee's new session (R52.8) (``POST /v1/runs/{runId}/steps/{stepId}:resume``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}:resume",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def reassign_step(
        self, run_id: str, step_id: str, body: StepReassign, *, idempotency_key: str | None = None
    ) -> Step:
        """Reassign an unverified or pending step to another member or agent, with a reason (R52.8) (``POST /v1/runs/{runId}/steps/{stepId}:reassign``)."""
        return self.request(
            "POST",
            f"/v1/runs/{segment(run_id)}/steps/{segment(step_id)}:reassign",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def post_activity_checkpoint(
        self, activity_id: str, body: CheckpointCreate, *, idempotency_key: str | None = None
    ) -> StepCheckpoint:
        """Record a checkpoint of a running activity with a resume note (R52.7) (``POST /v1/activities/{activityId}/checkpoints``)."""
        return self.request(
            "POST",
            f"/v1/activities/{segment(activity_id)}/checkpoints",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def list_findings(
        self,
        *,
        project: str | None = None,
        item: str | None = None,
        step: str | None = None,
        topic: str | None = None,
        cites: str | None = None,
        mark: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> FindingPage:
        """List findings with their citations and marks (R44.6) (``GET /v1/findings``)."""
        return self.request(
            "GET",
            "/v1/findings",
            params={
                "project": project,
                "item": item,
                "step": step,
                "topic": topic,
                "cites": cites,
                "mark": mark,
                "cursor": cursor,
                "limit": limit,
                "as_of": as_of,
            },
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def record_finding(self, body: FindingCreate, *, idempotency_key: str | None = None) -> Finding:
        """Record a finding with at least one citation (R44.1, R44.2, ADR 0032) (``POST /v1/findings``)."""
        return self.request(
            "POST",
            "/v1/findings",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def get_finding(
        self, result_id: str, *, as_of: str | None = None, min_position: int | str | None = None
    ) -> Finding:
        """Read a finding with its citations, their latest fact check and the deliverables that used it (``GET /v1/findings/{resultId}``)."""
        return self.request(
            "GET",
            f"/v1/findings/{segment(result_id)}",
            params={"as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def list_corpus_entries(
        self,
        source_id: str,
        *,
        corpus_version: int | None = None,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> CorpusEntryPage:
        """List the entries of a research corpus at its current or a given version (R42.4) (``GET /v1/sources/{sourceId}/corpus-entries``)."""
        return self.request(
            "GET",
            f"/v1/sources/{segment(source_id)}/corpus-entries",
            params={"corpus_version": corpus_version, "cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def add_corpus_entry(
        self, source_id: str, body: CorpusEntryCreate, *, idempotency_key: str | None = None
    ) -> CorpusEntry:
        """Add an entry to a research corpus; the corpus gets a new version (R42.4) (``POST /v1/sources/{sourceId}/corpus-entries``)."""
        return self.request(
            "POST",
            f"/v1/sources/{segment(source_id)}/corpus-entries",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def remove_corpus_entry(self, source_id: str, corpus_entry_id: str, *, idempotency_key: str | None = None) -> None:
        """Remove an entry from a research corpus; the corpus gets a new version and the entry stays in the old ones (``DELETE /v1/sources/{sourceId}/corpus-entries/{corpusEntryId}``)."""
        self.request(
            "DELETE",
            f"/v1/sources/{segment(source_id)}/corpus-entries/{segment(corpus_entry_id)}",
            idempotency_key=idempotency_key,
        )
        return None

    def list_document_aliases(
        self,
        source_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
        as_of: str | None = None,
        min_position: int | str | None = None,
    ) -> DocumentAliasPage:
        """List the URI and provider id pairs baton learned for a documents source (ADR 0031) (``GET /v1/sources/{sourceId}/document-aliases``)."""
        return self.request(
            "GET",
            f"/v1/sources/{segment(source_id)}/document-aliases",
            params={"cursor": cursor, "limit": limit, "as_of": as_of},
            headers={"Baton-Min-Position": text(min_position)},
        ).json()

    def report_document_alias(
        self, source_id: str, body: DocumentAliasCreate, *, idempotency_key: str | None = None
    ) -> DocumentAlias:
        """Report that a URI and a provider id name the same document (``POST /v1/sources/{sourceId}/document-aliases``)."""
        return self.request(
            "POST",
            f"/v1/sources/{segment(source_id)}/document-aliases",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def post_watch_events(self, body: WatchEventBatch, *, idempotency_key: str | None = None) -> WatchResult:
        """Report what baton watch observed in mapped folder sources, and get the conflicts to notify (R47, ADR 0039) (``POST /v1/watch/events``)."""
        return self.request(
            "POST",
            "/v1/watch/events",
            json=body,
            idempotency_key=idempotency_key,
        ).json()

    def verify_state(
        self, body: StateVerificationRequest, *, idempotency_key: str | None = None
    ) -> StateVerificationResult:
        """Check that the state tables agree with the journal for claims, work items, handoffs and runs (R50.8) (``POST /v1/journal/state-verifications``)."""
        return self.request(
            "POST",
            "/v1/journal/state-verifications",
            json=body,
            idempotency_key=idempotency_key,
        ).json()
