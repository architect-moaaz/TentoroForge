"""DeployProvider — the abstract seam that hides target-specific plumbing.

Every provider (VercelDeployProvider, AwsDeployProvider…) implements the
same async-generator `publish()` method and yields DeployEvent objects.
The router streams those events verbatim to the editor UI over SSE. The
provider owns talking to the actual API (Vercel, AWS, whatever) and
mutating the Deployment row.

Contract:
  - publish() MUST end with a DeployEvent whose stage is "done" (data.url
    set) or "error" (message set). No open-ended streams.
  - publish() MUST persist the Deployment row's status transitions —
    the router doesn't touch the DB during publish.
  - Any exception mid-publish MUST be caught and translated into a
    stage="error" event; never let a raw traceback leak to the UI.

Adding AWS later means implementing this Protocol against CodeBuild /
ECR / App Runner / Aurora / Route 53. The router, SSE, deployments
table, publish button, and history UI stay unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Literal, Optional, Protocol, runtime_checkable

DeployStage = Literal[
    "snapshot",       # packing app source into the upload payload
    "provision_db",   # creating / reusing the app's Postgres database
    "migrate",        # running drizzle-kit push (usually at build time)
    "upload",         # transferring the source to the target
    "build",          # target-side build (next build, docker build, …)
    "activate",       # rolling the new version to production
    "done",           # terminal success — data.url must be set
    "error",          # terminal failure — message must be set
    "smoke",          # the live app is asked whether its database answers
    "smoke_failed",   # live, with its database unhealthy
]


@dataclass
class DeployEvent:
    """One stage tick, streamed to the editor as an SSE frame.

    `progress` is optional 0..1 within the stage — the UI shows a bar
    for stages that report it, a spinner otherwise. `data` carries the
    terminal payload (url on done, extra context on any stage).
    """

    stage: DeployStage
    message: str
    progress: Optional[float] = None
    data: Optional[dict] = None


@dataclass
class DeploySnapshot:
    """Everything a provider needs to publish an app.

    Assembled by the router from Project + PlatformIntegration rows,
    then handed to the provider. `existing_deployment_id` is set on
    redeploy so the provider can reuse the same Vercel project + Neon
    database instead of creating fresh ones (which would orphan the
    previous deployment).
    """

    project_id: str
    project_slug: str
    output_dir: str
    integrations: dict[str, str] = field(default_factory=dict)
    #: The app's payment gateways' keys for this side (`services.payments`),
    #: applied after the side's own key rules; and the payment variables this
    #: side must NOT carry (a gateway no longer chosen, a live key on Test).
    payments_env: dict[str, str] = field(default_factory=dict)
    remove_env: tuple[str, ...] = ()
    existing_deployment_id: Optional[str] = None
    triggered_by: Optional[str] = None  # platform user id, for audit
    #: Which side of the app this publish goes to: "production" (the live
    #: app) or "test" (`services.deploy.environments`).
    environment: str = "production"
    #: Promote: the test deployment whose exact files go to production.
    promote_from: Optional[str] = None
    #: The test side's database is started again from demo data first.
    reset_test_data: bool = False
    #: Who the test side may email: the organisation's own members.
    test_recipients: tuple[str, ...] = ()
    #: Where it runs (`services.deploy.regions`): the Neon region a new
    #: database is made in, and the Vercel region for its functions (None:
    #: Vercel's own default, left as it is).
    neon_region: str = "aws-us-east-2"
    vercel_region: Optional[str] = None
    #: A host whose address is known only once the publish has made its
    #: resources (Azure) gets the address-dependent settings from here:
    #: `await address_env(db, "https://…")` → (payments_env, remove_env).
    #: None: `payments_env` and `remove_env` above already hold them.
    address_env: Optional[Callable[[Any, str], Awaitable[tuple[dict, tuple]]]] = None
    #: PUBLISHED FROM A CHOSEN COMMIT (`services.git_repos.commit_tree`): `output_dir` is that commit's tree,
    #: checked out apart from the app's folder, which has no git of its own; the deployment row records this sha
    #: and subject. None: the app's folder as it is now, whose HEAD is read as before.
    source_commit: Optional[str] = None
    source_subject: Optional[str] = None


@runtime_checkable
class DeployProvider(Protocol):
    """Every deploy target implements this. Currently: Vercel; later: AWS.

    Made runtime_checkable so the router's provider registry can validate
    concrete implementations at import time.
    """

    name: str

    def publish(self, snapshot: DeploySnapshot) -> AsyncIterator[DeployEvent]:
        """Publish an app to this target. See module-level contract."""
        ...

    async def destroy(self, deployment_id: str) -> None:
        """Tear down all resources for a deployment (Vercel project +
        Neon database, or the AWS equivalent). Called when a user
        deletes their project."""
        ...
