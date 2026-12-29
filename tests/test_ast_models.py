from ovid_native.ast import get_ast_grep_version, list_supported_ast_languages


def test_supported_language_metadata_and_embedded_version() -> None:
    languages = list_supported_ast_languages()
    python = next(language for language in languages if language.identifier == 'python')
    assert {'py', 'python'} <= set(python.aliases)
    assert {'py', 'pyi'} <= set(python.extensions)
    assert get_ast_grep_version() == '0.45.1'
