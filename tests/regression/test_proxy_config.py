"""
Proxy/onion configuration wiring, from the Phase 4 Tor audit.

None of these need tor or stem: they are pure configuration-handling
defects that a live run would only reveal at the worst moment.

* ``Proxy.proxy = (...)`` / ``Proxy.onion_proxy = (...)`` assigned to the
  **class**, which replaces the property descriptor with a plain tuple
  instead of calling its setter. The validation was therefore dead, and
  ``onionsocksport`` — read with ``safeGet``, i.e. as a *string* — reached
  ``socket.connect((host, port))`` on the first ``.onion`` dial. That
  TypeError kills BMNetworkThread, and the daemon keeps running without a
  network.
* ``getListeningIP`` picked ``onionbindip`` for an onion node and then
  overwrote it unconditionally with ``network.bind`` whenever
  ``sockslisten`` was set — and ``sockslisten`` is precisely what has to
  be enabled to get a hidden service. Every onion node therefore listened
  on all interfaces, exposing on the operator's clearnet IP the same port
  the hidden service answers on.
* ``start_proxyconfig`` caught only ``TypeError``, so any other failure
  inside a proxy plugin escaped ``Main.start()``; the non-daemon sql and
  objectProcessor threads then keep the wedged process alive.
"""

import pytest

from bmconfigparser import config
from network.connectionpool import BMConnectionPool
from network.proxy import Proxy


@pytest.fixture
def clean_proxy():
    """Restore the class-level proxy state after each test"""
    saved = (Proxy._proxy, Proxy._onion_proxy)
    yield
    Proxy._proxy, Proxy._onion_proxy = saved


@pytest.fixture
def temp_config():
    """Undo any setTemp done by a test"""
    yield config
    config._temp.clear()


# --------------------------------------------------------------------------- #
# Proxy address setters                                                        #
# --------------------------------------------------------------------------- #
def test_set_proxy_keeps_the_property_descriptor(clean_proxy):
    """The class attribute must stay a property, not become a tuple"""
    Proxy.set_proxy(('127.0.0.1', 9050))
    assert isinstance(Proxy.__dict__['proxy'], property)
    assert isinstance(Proxy.__dict__['onion_proxy'], property)
    assert Proxy._proxy == ('127.0.0.1', 9050)


def test_set_proxy_rejects_a_string_port(clean_proxy):
    """socket.connect() needs an int; a str port kills the network thread"""
    with pytest.raises(ValueError):
        Proxy.set_proxy(('127.0.0.1', '9050'))


@pytest.mark.parametrize('bad', [
    None, (), ('127.0.0.1',), '127.0.0.1:9050', ('127.0.0.1', None),
    (9050, '127.0.0.1'), ('127.0.0.1', True),
])
def test_set_proxy_rejects_malformed_addresses(clean_proxy, bad):
    with pytest.raises(ValueError):
        Proxy.set_proxy(bad)


def test_set_onion_proxy_accepts_none(clean_proxy):
    Proxy.set_onion_proxy(None)
    assert Proxy._onion_proxy is None
    assert isinstance(Proxy.__dict__['onion_proxy'], property)


def test_set_onion_proxy_rejects_a_string_port(clean_proxy):
    with pytest.raises(ValueError):
        Proxy.set_onion_proxy(('127.0.0.1', '9050'))


def test_instances_see_the_configured_proxy(clean_proxy):
    """Instance attribute access must still resolve through the property"""
    Proxy.set_proxy(('10.0.0.1', 1080))
    Proxy.set_onion_proxy(('10.0.0.2', 9150))
    instance = Proxy.__new__(Proxy)          # no socket setup needed
    assert instance.proxy == ('10.0.0.1', 1080)
    assert instance.onion_proxy == ('10.0.0.2', 9150)


# --------------------------------------------------------------------------- #
# Listening interface                                                          #
# --------------------------------------------------------------------------- #
ONION = 't33a5rcgcv4cvoopvqhf6nwcyrfcghqb7wrexef3noncntcgyqrpgwqd.onion'


def test_onion_node_listens_on_onionbindip(temp_config):
    """sockslisten is required for a hidden service and must not leak"""
    temp_config.setTemp('bitmessagesettings', 'onionhostname', ONION)
    temp_config.setTemp('bitmessagesettings', 'onionbindip', '127.0.0.1')
    temp_config.setTemp('bitmessagesettings', 'sockslisten', 'true')
    temp_config.setTemp('network', 'bind', '')
    assert BMConnectionPool.getListeningIP() == '127.0.0.1'


def test_onion_node_honours_explicit_bind(temp_config):
    """An operator who sets network.bind still gets what they asked for"""
    temp_config.setTemp('bitmessagesettings', 'onionhostname', ONION)
    temp_config.setTemp('bitmessagesettings', 'onionbindip', '127.0.0.1')
    temp_config.setTemp('bitmessagesettings', 'sockslisten', 'true')
    temp_config.setTemp('network', 'bind', '10.1.2.3')
    assert BMConnectionPool.getListeningIP() == '10.1.2.3'


def test_clearnet_node_with_sockslisten_still_uses_bind(temp_config):
    """Unchanged behaviour for nodes without a hidden service"""
    temp_config.setTemp('bitmessagesettings', 'onionhostname', '')
    temp_config.setTemp('bitmessagesettings', 'sockslisten', 'true')
    temp_config.setTemp('network', 'bind', '')
    assert BMConnectionPool.getListeningIP() == ''


# --------------------------------------------------------------------------- #
# Plugin failures must not escape startup                                      #
# --------------------------------------------------------------------------- #
def test_proxy_plugin_exception_sets_dontconnect(monkeypatch, temp_config):
    """Any plugin failure fails closed instead of killing Main.start()"""
    import helper_startup

    class PluginExploded(Exception):
        """stand-in for stem.ControllerError and friends"""

    def exploding_plugin(*args, **kwargs):
        def connect_plugin(_config):
            raise PluginExploded('control port said no')
        return connect_plugin

    temp_config.setTemp('bitmessagesettings', 'socksproxytype', 'stem')
    temp_config.setTemp('bitmessagesettings', 'dontconnect', 'false')
    monkeypatch.setattr(helper_startup, 'get_plugin', exploding_plugin)
    monkeypatch.setattr(helper_startup.config_ready, 'wait', lambda: None)

    helper_startup.start_proxyconfig()       # must not raise

    assert temp_config.safeGetBoolean('bitmessagesettings', 'dontconnect')


def test_proxy_plugin_returning_false_sets_dontconnect(
        monkeypatch, temp_config):
    import helper_startup

    monkeypatch.setattr(
        helper_startup, 'get_plugin',
        lambda *a, **kw: (lambda _config: False))
    monkeypatch.setattr(helper_startup.config_ready, 'wait', lambda: None)
    temp_config.setTemp('bitmessagesettings', 'socksproxytype', 'stem')
    temp_config.setTemp('bitmessagesettings', 'dontconnect', 'false')

    helper_startup.start_proxyconfig()

    assert temp_config.safeGetBoolean('bitmessagesettings', 'dontconnect')


def test_successful_plugin_leaves_dontconnect_alone(monkeypatch, temp_config):
    import helper_startup

    monkeypatch.setattr(
        helper_startup, 'get_plugin',
        lambda *a, **kw: (lambda _config: True))
    monkeypatch.setattr(helper_startup.config_ready, 'wait', lambda: None)
    temp_config.setTemp('bitmessagesettings', 'socksproxytype', 'stem')
    temp_config.setTemp('bitmessagesettings', 'dontconnect', 'false')

    helper_startup.start_proxyconfig()

    assert not temp_config.safeGetBoolean('bitmessagesettings', 'dontconnect')
