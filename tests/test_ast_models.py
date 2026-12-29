from ovid_native.ast import list_supported_ast_languages


def test_supported_language_metadata() -> None:
    languages = list_supported_ast_languages()
    python = next(language for language in languages if language.identifier == 'python')
    assert {'py', 'python'} <= set(python.aliases)
    assert {'py', 'pyi'} <= set(python.extensions)
