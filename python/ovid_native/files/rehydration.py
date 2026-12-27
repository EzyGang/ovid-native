from collections.abc import Iterable

from ovid_core.capabilities.history import HistoryProcessorCapability
from ovid_core.messages import AgentMessage, ToolReturnPart
from ovid_core.runtime import ConversationId, RunContext
from pydantic import JsonValue, ValidationError

from ovid_native.workspace.models import WorkspaceSession
from ovid_native.workspace.rehydration import WorkspaceRehydrationRequest


def build_observation_rehydration[Deps](workspace: WorkspaceSession) -> HistoryProcessorCapability[Deps]:
    """Restore the observation receipts of a stored conversation once per capability, before its first request.

    A new workspace session has an empty observation ledger, so build one capability for each session.
    The capability never changes the messages.
    """
    rehydrated: set[ConversationId] = set()

    async def rehydrate(context: RunContext[Deps], messages: tuple[AgentMessage, ...]) -> tuple[AgentMessage, ...]:
        if context.conversation_id in rehydrated:
            return messages
        rehydrated.add(context.conversation_id)

        # A return stored before tool metadata moved out of band keeps it in a `{content, metadata}` envelope.
        requests = collect_receipts_from_tool_results(
            part.metadata
            if part.metadata is not None or not isinstance(part.content, dict)
            else part.content.get('metadata')
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        )
        if requests:
            await workspace.observations.rehydrate(requests)

        return messages

    return HistoryProcessorCapability[Deps](
        id='ovid_native.observation_rehydration',
        description='Restores the file observations of a stored conversation after a restart.',
        processor=rehydrate,
    )


def collect_receipts_from_tool_results(metadata: Iterable[JsonValue]) -> tuple[WorkspaceRehydrationRequest, ...]:
    """Return requests in transcript order and ignore values without a valid `observations` list.

    The metadata of an Ovid Core `read` result keeps the list in its `resource` field.
    """
    requests: list[WorkspaceRehydrationRequest] = []
    for value in metadata:
        source = value.get('resource', value) if isinstance(value, dict) else None
        observations = source.get('observations') if isinstance(source, dict) else None
        if not isinstance(observations, list):
            continue
        for observation in observations:
            if not isinstance(observation, dict):
                continue
            try:
                requests.append(
                    WorkspaceRehydrationRequest.model_validate(
                        {name: observation.get(name) for name in WorkspaceRehydrationRequest.model_fields}
                    )
                )
            except ValidationError:
                continue

    return tuple(requests)
