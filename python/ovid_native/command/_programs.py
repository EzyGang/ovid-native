def get_program(word: str) -> str:
    return word.replace('\\', '/').rpartition('/')[2].lower().removesuffix('.exe')
