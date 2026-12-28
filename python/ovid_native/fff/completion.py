from ovid_core.models import BaseModel

from ovid_native.fff.errors import FffQueryError
from ovid_native.fff.models import FffConstraints, FffFindRequest, FffPathMatch
from ovid_native.workspace.models import WorkspaceFffProvider


class PathCompletion(BaseModel):
    """The ranked paths for a text. Without `index_complete`, a later call can find more paths."""

    matches: tuple[FffPathMatch, ...] = ()
    index_complete: bool = True


async def complete_path(provider: WorkspaceFffProvider, text: str, *, limit: int = 20) -> PathCompletion:
    """Find the files and folders that a user can mean with `text`. A text that ends with `/` lists that folder."""
    # A fuzzy query that ends with `/` matches only folders, so a folder constraint lists the files under it too.
    # The user can type a folder name without its parents, so a relative folder matches at each depth.
    folder = text if text.startswith('/') else f'**/{text}'
    request = (
        FffFindRequest(query='', constraints=FffConstraints(include=(folder,)), kind='any', limit=limit)
        if text.endswith('/')
        else FffFindRequest(query=text, kind='any', limit=limit)
    )
    try:
        result = await provider.find(request)
    except FffQueryError:
        # FFF rejects a query without a letter or digit, such as a bare `@`, and a folder name with a space.
        return PathCompletion()

    matches = tuple(match for match in result.matches if match.path != text)
    return PathCompletion(matches=matches, index_complete=result.index_complete)
