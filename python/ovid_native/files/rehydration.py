from collections.abc import Iterable

from pydantic import JsonValue, ValidationError

from ovid_native.workspace.rehydration import WorkspaceRehydrationRequest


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
