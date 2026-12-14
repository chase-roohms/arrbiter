from ..tools import Catalog
from . import arr, bazarr, downloads, inbox, plex, seerr, stack


def build(settings, transport=None):
    catalog = Catalog(settings, transport)
    for name in settings.endpoints:
        if name in ("sonarr", "radarr", "prowlarr"):
            arr.register(catalog, name)
        else:
            {
                "seerr": seerr.register,
                "bazarr": bazarr.register,
                "plex": plex.plex,
                "tautulli": plex.tautulli,
                "qbittorrent": downloads.qbittorrent,
                "sabnzbd": downloads.sabnzbd,
            }[name](catalog)
    if settings.inbox is not None and "sabnzbd" in settings.endpoints:
        inbox.register(catalog)
    stack.register(catalog)
    if not catalog.actions or settings.allowed - catalog.actions.keys():
        raise ValueError("ARRCHIMEDES_TOOLS must name available tools")
    return catalog
