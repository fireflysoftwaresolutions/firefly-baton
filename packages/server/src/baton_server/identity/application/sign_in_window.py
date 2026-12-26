"""The suspension window when a member leaves the company without SCIM (ADR 0049 decision 10, ADR 0051 decision 3,
D294, D297, D303, D328, R61.10).

While an organization's provider is on, a member who holds an identity at it stops working once their last
accepted sign-in is older than the organization's window: their device, session, runner, delegated, connector and
admin tokens answer 401 ``provider-required``, and so do their MCP connector tokens. Every time it reads is baton's
own record of an accepted sign-in (``member_identities.last_sign_in_at``), never a provider's claim (D308); the rule
itself is ``sign_in_policy.suspension``. A service account is outside the provider; a member with no identity at the
provider, and every member while it is off, keep today's rules.
"""

from __future__ import annotations

import uuid

from pyfly.container import service

from baton_protocol.problems import ProblemType
from baton_server.identity.application.ports import (
    IdentityProviderRepository,
    MemberIdentityRepository,
    SignInPolicyRepository,
)
from baton_server.identity.domain.sign_in_policy import (
    DEFAULT_SUSPEND_AFTER_DAYS,
    ProviderStatus,
    Suspension,
    suspension,
)
from baton_server.shared.kernel.clock import DatabaseClock
from baton_server.shared.kernel.errors import Unauthorized

SUSPENDED = "Sign in through your organization's provider so your agents and devices work again."


@service
class SignInWindow:
    def __init__(
        self,
        providers: IdentityProviderRepository,
        policies: SignInPolicyRepository,
        identities: MemberIdentityRepository,
        clock: DatabaseClock,
    ) -> None:
        self._providers = providers
        self._policies = policies
        self._identities = identities
        self._clock = clock

    async def of_member(self, org_id: uuid.UUID, member_id: uuid.UUID) -> Suspension:
        """In the organization's unit: where the member stands under the window."""
        stored = await self._providers.current(org_id)
        provider = stored.provider if stored is not None else None
        if provider is None or provider.status is not ProviderStatus.ON:
            return Suspension(applies=False)
        policy = await self._policies.get(org_id)
        times = await self._identities.provider_times(org_id, provider.id, member_ids=[member_id])
        return suspension(
            times.get(member_id),
            turned_on_at=provider.turned_on_at,
            required_since=policy.required_since if policy is not None else None,
            window_days=policy.suspend_after_days if policy is not None else DEFAULT_SUSPEND_AFTER_DAYS,
            service_account=False,
            now=await self._clock.now(),
        )

    async def refuse_if_suspended(self, org_id: uuid.UUID, member_id: uuid.UUID) -> None:
        """401 ``provider-required`` for a member the window stopped."""
        if (await self.of_member(org_id, member_id)).suspended:
            raise Unauthorized(SUSPENDED, slug=ProblemType.PROVIDER_REQUIRED)
