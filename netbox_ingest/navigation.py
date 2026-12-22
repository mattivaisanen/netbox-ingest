"""The plugin's own menu, Ingest, with a page for each kind of record."""
from django.utils.translation import gettext_lazy as _

from netbox.plugins import PluginMenu, PluginMenuButton, PluginMenuItem


def _item(name, label, add=False):
    """A link to a model's list, with an Add button if it has one."""
    buttons = [PluginMenuButton(
        link=f'plugins:netbox_ingest:{name}_add', title=_('Add'), icon_class='mdi mdi-plus-thick',
        permissions=[f'netbox_ingest.add_{name}'],
    )] if add else []
    return PluginMenuItem(
        link=f'plugins:netbox_ingest:{name}_list', link_text=label, permissions=[f'netbox_ingest.view_{name}'],
        buttons=buttons,
    )


menu = PluginMenu(
    label=_('Ingest'),
    icon_class='mdi mdi-database-import-outline',
    groups=(
        (_('Setup'), (_item('source', _('Sources'), add=True), _item('mapping', _('Mappings')))),
        (_('History'), (_item('run', _('Runs')),)),
    ),
)
