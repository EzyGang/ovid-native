import secrets

from ovid_core.agents import AgentDefinition, AgentFactory
from ovid_core.models import BaseModel
from ovid_core.persistence import ConversationStore
from ovid_core.policy import AgentRunPolicy, AgentUsageLimits
from ovid_core.read import ReadCapability
from ovid_core.routing import ModelRef
from ovid_core.server import AgentRegistration, ASGIApplication, AuthorizationResult, RequestContext, create_agent_app
from ovid_core.services import AgentServices
from pydantic import Field

from ovid_native.files import WorkspaceFileReadsCapability
from ovid_native.search import SearchCapability
from ovid_native.workspace.service import NativeWorkspaceSession, create_workspace_binding


class Answer(BaseModel):
    text: str
    sources: tuple[str, ...] = Field(description='The files that contain the answer.')


async def build_app(
    factory: AgentFactory, *, documents: NativeWorkspaceSession, store: ConversationStore, token: str
) -> ASGIApplication:
    """Build the HTTP server. Each client with the `token` can ask, and can continue each conversation."""

    async def authorize(context: RequestContext, _agent_id: str, /) -> AuthorizationResult:
        given = context.get_header('authorization') or ''
        allowed = secrets.compare_digest(given.encode(), f'Bearer {token}'.encode())
        return AuthorizationResult(allowed=allowed, principal='reader')

    agent = await factory.build(
        AgentDefinition[None, Answer](
            model=ModelRef(name='main'),
            deps_type=type(None),
            output_type=Answer,
            instructions=('Answer from the documents only. Say so when they do not contain the answer.',),
            capabilities=(ReadCapability(), SearchCapability(), WorkspaceFileReadsCapability(only_workspace=True)),
            services=AgentServices((create_workspace_binding(documents),)),
            policy=AgentRunPolicy(limits=AgentUsageLimits(requests=20), timeout_seconds=300),
        )
    )
    registration = AgentRegistration(id='documents', description='Answers questions about the documents', agent=agent)
    return create_agent_app(agents=(registration,), authorize=authorize, store=store, shutdown=documents.close)
