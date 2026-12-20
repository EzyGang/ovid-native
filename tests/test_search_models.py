from importlib.metadata import metadata
from typing import get_args

import pytest
from pydantic import ValidationError

from ovid_native.fff.models import FffLimits
from ovid_native.fff.tools import FffGrepTool, FffMultiGrepTool
from ovid_native.search import (
    GlobFileType,
    GlobOrder,
    GlobRequest,
    GrepLargeFileMode,
    GrepPatternMode,
    GrepRegexEngine,
    GrepRequest,
    GrepToolRequest,
    SearchCompletion,
    SearchLimits,
    SearchScanOptions,
)
from ovid_native.search.tools import GrepTool


def test_search_models_validate_bounds_and_defaults() -> None:
    with pytest.raises(ValidationError):
        SearchLimits(max_scan_files=0)
    with pytest.raises(ValidationError):
        GlobRequest(limit=0)
    with pytest.raises(ValidationError):
        GrepRequest(pattern='x', file_offset=-1)

    direct = GrepRequest(pattern='x')
    tool = GrepToolRequest(pattern='x')
    assert direct.mode == 'regex'
    assert tool.mode == 'auto'
    assert direct.scan == SearchScanOptions()
    assert direct.scan is not GrepRequest(pattern='y').scan


def test_search_literal_contracts_and_distribution_profiles() -> None:
    assert set(get_args(SearchCompletion)) == {'complete', 'file_limit_reached', 'deadline_reached'}
    assert set(get_args(GlobOrder)) == {'path', 'modified_desc'}
    assert set(get_args(GlobFileType)) == {'file', 'directory', 'any'}
    assert set(get_args(GrepPatternMode)) == {'regex', 'literal', 'auto'}
    assert set(get_args(GrepRegexEngine)) == {'rust', 'pcre2'}
    assert set(get_args(GrepLargeFileMode)) == {'skip', 'prefix'}

    profiles = metadata('ovid-native').get_all('Provides-Extra')
    assert profiles is not None
    assert {'ast', 'search', 'all'} <= set(profiles)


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
