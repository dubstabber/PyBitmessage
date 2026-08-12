"""
Plugin discovery (``src/plugins/plugin.py``) after the Phase 3 port from
``pkg_resources.iter_entry_points`` to ``importlib.metadata.entry_points``.

``pkg_resources`` is deprecated with a removal window already open
(setuptools warns "slated for removal as early as 2025-11-30"), and keeping
it made setuptools a *runtime* dependency. These tests characterize the
loader's semantics so the swap (and any future one) cannot silently change
them:

* the group is namespaced with ``bitmessage.``
* ``name``/``point`` filtering
* the ``fallback`` plugin is yielded last
* broken entry points (import failures, missing ``connect_plugin``) are
  skipped instead of raising
"""

import sys
import types

import plugins.plugin as plugin_mod
from plugins.plugin import get_plugin, get_plugins


class FakeEntryPoint(object):
    """Duck-typed stand-in for importlib.metadata.EntryPoint."""

    def __init__(self, name, target=None, exc=None):
        self.name = name
        self._target = target
        self._exc = exc

    def load(self):
        if self._exc is not None:
            raise self._exc
        return self._target


def _module_with_plugin(marker):
    mod = types.ModuleType('fake_plugin_%s' % marker)
    mod.connect_plugin = marker
    return mod


def _patch_entry_points(monkeypatch, eps, seen_groups=None):
    def fake_entry_points(group=None):
        if seen_groups is not None:
            seen_groups.append(group)
        return list(eps)
    monkeypatch.setattr(plugin_mod, 'entry_points', fake_entry_points)


def test_no_pkg_resources_dependency():
    """The loader must not import setuptools' pkg_resources anymore"""
    assert not hasattr(plugin_mod, 'pkg_resources')
    with open(plugin_mod.__file__) as src:
        assert 'pkg_resources' not in src.read()


def test_group_is_namespaced(monkeypatch):
    """get_plugins('proxyconfig') queries group 'bitmessage.proxyconfig'"""
    seen = []
    _patch_entry_points(monkeypatch, [], seen_groups=seen)
    list(get_plugins('proxyconfig'))
    assert seen == ['bitmessage.proxyconfig']


def test_yields_connect_plugin(monkeypatch):
    eps = [
        FakeEntryPoint('one', _module_with_plugin('P1')),
        FakeEntryPoint('two', _module_with_plugin('P2')),
    ]
    _patch_entry_points(monkeypatch, eps)
    assert list(get_plugins('g')) == ['P1', 'P2']


def test_name_filter_exact_match(monkeypatch):
    """name= selects that plugin whatever the entry point order.

    The original condition parsed as '(name and ep.name == name) or (not
    point) or ...', so with point='' it matched everything and
    start_proxyconfig() applied whichever proxyconfig plugin happened to
    come first instead of the configured socksproxytype -- i.e. traffic
    could bypass the proxy the user asked for. The non-matching entry
    point is deliberately listed first here.
    """
    eps = [
        FakeEntryPoint('other', _module_with_plugin('OTHER')),
        FakeEntryPoint('stem', _module_with_plugin('STEM')),
    ]
    _patch_entry_points(monkeypatch, eps)
    # matches helper_startup.py: get_plugin('proxyconfig', name=proxy_type)
    assert get_plugin('proxyconfig', name='stem') == 'STEM'


def test_name_filter_rejects_unknown_name(monkeypatch):
    """An unconfigured plugin name must yield nothing, not a stand-in"""
    eps = [FakeEntryPoint('stem', _module_with_plugin('STEM'))]
    _patch_entry_points(monkeypatch, eps)
    assert get_plugin('proxyconfig', name='some-other-proxy') is None


def test_point_prefix_filter(monkeypatch):
    eps = [
        FakeEntryPoint('address.qrcode', _module_with_plugin('QR')),
        FakeEntryPoint('sound.theme', _module_with_plugin('SND')),
    ]
    _patch_entry_points(monkeypatch, eps)
    # matches bitmessageqt: get_plugins('gui.menu', 'address')
    assert list(get_plugins('gui.menu', 'address')) == ['QR']


def test_fallback_yields_last(monkeypatch):
    eps = [
        FakeEntryPoint('file.fallback', _module_with_plugin('FB')),
        FakeEntryPoint('file.gstreamer', _module_with_plugin('GST')),
    ]
    _patch_entry_points(monkeypatch, eps)
    # matches bitmessageqt: get_plugins('notification.sound', 'file',
    #                                   fallback='file.fallback')
    assert list(
        get_plugins('notification.sound', 'file', fallback='file.fallback')
    ) == ['GST', 'FB']


def test_broken_plugins_are_skipped(monkeypatch):
    """Load errors must skip the plugin, not kill discovery"""
    eps = [
        FakeEntryPoint('missing-dep', exc=ImportError('no such module')),
        FakeEntryPoint(
            'missing-extra',
            exc=ModuleNotFoundError('extra not installed')),
        FakeEntryPoint('no-attr', types.ModuleType('empty')),  # AttributeError
        FakeEntryPoint('bad-value', exc=ValueError('bogus')),
        FakeEntryPoint('good', _module_with_plugin('OK')),
    ]
    _patch_entry_points(monkeypatch, eps)
    assert list(get_plugins('g')) == ['OK']


def test_get_plugin_returns_none_when_empty(monkeypatch):
    _patch_entry_points(monkeypatch, [])
    assert get_plugin('g') is None


def test_real_entry_points_query_works():
    """The real importlib.metadata path executes on this interpreter.

    PyBitmessage is usually not installed in the test environment, so no
    plugins are expected -- the point is that the 3.10+ ``group=`` keyword
    API exists and the query does not raise.
    """
    result = list(get_plugins('proxyconfig'))
    for connect_plugin in result:  # if installed: yields callables
        assert callable(connect_plugin)


def test_helper_startup_still_finds_loader():
    """helper_startup imports get_plugin guarded; must resolve after port"""
    assert 'plugins.plugin' in sys.modules
    import helper_startup
    assert helper_startup.get_plugin is get_plugin
