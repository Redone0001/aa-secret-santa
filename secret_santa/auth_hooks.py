from allianceauth import hooks
from allianceauth.services.hooks import MenuItemHook, UrlHook

from . import urls
from .permissions import can_access


class SecretSantaMenuItem(MenuItemHook):
    def render(self, request):
        if can_access(request.user):
            return super().render(request)
        return ""


@hooks.register("menu_item_hook")
def register_menu():
    return SecretSantaMenuItem(
        "Secret Santa", "fas fa-gift fa-fw", "secret_santa:index",
        order=1100, navactive=["secret_santa:"],
    )


@hooks.register("url_hook")
def register_urls():
    return UrlHook(urls, "secret_santa", r"^secret-santa/")
