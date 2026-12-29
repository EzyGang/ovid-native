import pytest
from pydantic import ValidationError

from ovid_native.fff.models import FffLimits
from ovid_native.fff.tools import FffGrepTool, FffMultiGrepTool
from ovid_native.search import GrepRequest, GrepToolRequest, SearchLimits
from ovid_native.search.tools import GrepTool


def test_grep_tool_schemas_show_each_engine_limit() -> None:
    search, fff = SearchLimits(), FffLimits()
    fff_maximums = {
        'limit': fff.max_results,
        'matches_per_file': fff.max_matches_per_file,
        'context_before': fff.max_context_lines,
        'context_after': fff.max_context_lines,
        'timeout_seconds': fff.max_search_timeout_seconds,
    }
    expected = {
        GrepTool: {
            'file_limit': search.max_grep_files,
            'matches_per_file': search.max_matches_per_file,
            'context_before': search.max_context_lines,
            'context_after': search.max_context_lines,
            'timeout_seconds': search.max_timeout_seconds,
        },
        FffGrepTool: fff_maximums,
        FffMultiGrepTool: fff_maximums,
    }

    for tool, maximums in expected.items():
        properties = tool.args_type.model_json_schema()['properties']
        assert {name: properties[name]['maximum'] for name in maximums} == maximums
    with pytest.raises(ValidationError):
        GrepToolRequest(pattern='x', context_after=search.max_context_lines + 1)
    assert GrepRequest(pattern='x', file_limit=search.max_grep_files + 1).file_limit == search.max_grep_files + 1
