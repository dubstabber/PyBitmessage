# -*- coding: utf-8 -*-
"""
Operating with plugins
"""
import logging

from importlib.metadata import entry_points


logger = logging.getLogger('default')


def iter_entry_points(group):
    """
    :param str group: plugin group suffix (e.g. ``proxyconfig``)
    :return: entry points of the ``bitmessage.`` + *group* group
    """
    return entry_points(group='bitmessage.' + group)


def get_plugins(group, point='', name=None, fallback=None):
    """
    :param str group: plugin group
    :param str point: plugin name prefix
    :param name: exact plugin name
    :param fallback: fallback plugin name

    Iterate through plugins (``connect_plugin`` attribute of entry point).
    If ``name`` is given only the plugin with exactly that name is
    yielded, otherwise every plugin whose name starts with ``point``
    (all of them when ``point`` is empty).
    If ``fallback`` kwarg specified, plugin with that name yield last.
    """
    for ep in iter_entry_points(group):
        # `name` selects exactly one plugin, `point` a prefix. The
        # original expression parsed as
        # `(name and ep.name == name) or (not point) or ...`, so with the
        # default point='' it was always true and `name` never filtered:
        # start_proxyconfig() would apply whichever proxyconfig plugin
        # came first rather than the configured socksproxytype.
        if name:
            matched = ep.name == name
        else:
            matched = not point or ep.name.startswith(point)
        if matched:
            try:
                plugin = ep.load().connect_plugin
                if ep.name == fallback:
                    _fallback = plugin
                else:
                    yield plugin
            except (AttributeError,
                    ImportError,
                    ValueError):
                logger.debug(
                    'Problem while loading %s', ep.name, exc_info=True)
                continue
    try:
        yield _fallback
    except NameError:
        pass


def get_plugin(*args, **kwargs):
    """
    :return: first available plugin from :func:`get_plugins` if any.
    """
    for plugin in get_plugins(*args, **kwargs):
        return plugin
