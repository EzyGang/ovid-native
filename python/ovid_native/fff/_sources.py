import asyncio

from ovid_native.fff.models import FffGrepMatch, FffGrepResult
from ovid_native.workspace.evidence import (
    EditableSourceGroup,
    WorkspaceSourcePresenter,
    WorkspaceSourceSpanClaim,
    build_unobserved_group,
)


async def build_fff_source_groups(
    result: FffGrepResult,
    presenter: WorkspaceSourcePresenter,
) -> tuple[EditableSourceGroup, ...]:
    grouped: dict[str, list[FffGrepMatch]] = {}
    for match in result.matches:
        grouped.setdefault(match.path, []).append(match)
    return tuple(
        await asyncio.gather(
            *(
                _observe_fff_path(
                    path,
                    matches,
                    presenter,
                    revision=result.workspace_revision,
                )
                for path, matches in grouped.items()
            )
        )
    )


async def _observe_fff_path(
    path: str,
    matches: list[FffGrepMatch],
    presenter: WorkspaceSourcePresenter,
    *,
    revision: str | None,
) -> EditableSourceGroup:
    claimed = {line_number: text for match in matches for line_number, text in _collect_fff_lines(match)}
    reason = None
    if any(match.approximate for match in matches):
        reason = 'FFF match is approximate; rerun an exact source-producing tool'
    elif any(not match.match_ranges for match in matches):
        reason = 'FFF match has no exact source span; rerun an exact source-producing tool'
    if reason is not None:
        return build_unobserved_group(path=path, lines=claimed, reason=reason)
    return await presenter.observe_lines(
        path=path,
        revision=revision,
        lines=claimed,
        spans=_build_fff_spans(matches),
        purpose='fff_grep',
    )


def _collect_fff_lines(match: FffGrepMatch) -> tuple[tuple[int, str], ...]:
    return (
        *((line.line_number, line.text) for line in match.context_before),
        (match.line_number, match.line),
        *((line.line_number, line.text) for line in match.context_after),
    )


def _build_fff_spans(matches: list[FffGrepMatch]) -> tuple[WorkspaceSourceSpanClaim, ...]:
    return tuple(
        WorkspaceSourceSpanClaim(
            start_line=match.line_number,
            start_byte=match.byte_offset + byte_range.start,
            end_line=match.line_number,
            end_byte=match.byte_offset + byte_range.end,
        )
        for match in matches
        for byte_range in match.match_ranges
    )
