"""
Translating text
"""
import re

try:
    import state
except ImportError:
    from . import state

# Qt place markers: %1 .. %99 (Qt also accepts %01; findall keeps it simple).
_PLACEHOLDER = re.compile(r'%(\d\d?)')


class translateClass:
    """
    This is used so that the translateText function can be used
    when we are in daemon mode and not using any QT functions.
    """
    # pylint: disable=old-style-class,too-few-public-methods
    def __init__(self, context, text):
        self.context = context
        self.text = text

    def arg(self, _):
        """Replace argument placeholders"""
        if '%' in self.text:
            # This doesn't actually do anything with the arguments
            # because we don't have a UI in which to display this information anyway.
            return translateClass(self.context, self.text.replace('%', '', 1))
        return self.text


class TranslatedString(str):
    """
    A ``str`` that still answers ``.arg()``.

    Qt4's ``QApplication.translate`` handed back a ``QString``, whose
    ``arg()`` fills the lowest-numbered ``%n`` place marker.  PyQt6 returns
    a plain ``str``, and ``.arg()`` is called on translated strings from
    daemon threads (``class_singleWorker``, ``class_addressGenerator``,
    ``namecoin``, ``upnp``) as well as from the GUI -- so dropping the
    method would turn a status-bar update into an ``AttributeError`` deep
    inside a worker.  This keeps every existing call site working and
    keeps the ``%1``-style placeholders in the shipped ``.ts``/``.qm``
    catalogs valid.

    Text that has already been substituted in is never rescanned, so a
    user-controlled label containing ``%1`` cannot capture the next
    argument.
    """

    def __new__(cls, value, protected=()):
        obj = super(TranslatedString, cls).__new__(cls, value)
        obj.protected = tuple(protected)
        return obj

    def arg(self, *values):
        """Substitute the lowest-numbered remaining place marker(s)"""
        result = self
        for value in values:
            result = result._arg(value)
        return result

    def _arg(self, value):
        """Fill every occurrence of the single lowest-numbered marker"""
        text = str(self)
        protected = getattr(self, 'protected', ())

        def is_protected(match):
            # Overlap, not just start: "%%1".arg("5") yields "%5" whose digit
            # is substituted text, and a marker beginning at the *literal*
            # percent would otherwise re-consume it on the next .arg().
            return any(
                start < match.end() and match.start() < end
                for start, end in protected
            )

        markers = [
            m for m in _PLACEHOLDER.finditer(text) if not is_protected(m)
        ]
        if not markers:
            # Qt silently drops the value when nothing is left to fill.
            return self

        lowest = min(int(m.group(1)) for m in markers)
        targets = [m for m in markers if int(m.group(1)) == lowest]

        replacement = str(value)
        pieces = []
        spans = []
        pos = 0
        delta = 0
        for match in targets:
            pieces.append(text[pos:match.start()])
            start = match.start() + delta
            pieces.append(replacement)
            spans.append((start, start + len(replacement)))
            delta += len(replacement) - (match.end() - match.start())
            pos = match.end()
        pieces.append(text[pos:])

        for start, end in protected:
            shift = sum(
                len(replacement) - (m.end() - m.start())
                for m in targets if m.end() <= start
            )
            spans.append((start + shift, end + shift))

        return TranslatedString(''.join(pieces), tuple(sorted(spans)))


def _translate(context, text, disambiguation=None, n=None):
    # pylint: disable=unused-argument
    #
    # The 4th parameter used to be ``encoding``, always passed as the now
    # removed ``QCoreApplication.CodecForTr``, with the plural count ``n``
    # 5th.  Keeping the dead slot would have made the natural port --
    # deleting the CodecForTr argument -- shift ``n`` into ``encoding``,
    # silently dropping pluralisation at every call site.  Dropping the
    # slot instead turns that mistake into a TypeError.  Prefer the
    # keyword form ``_translate(ctx, text, None, n=count)``.
    return translateText(context, text, n)


def translateText(context, text, n=None):
    """Translate text in context"""
    try:
        enableGUI = state.enableGUI
    except AttributeError:  # inside the plugin
        enableGUI = True
    if enableGUI:
        try:
            from PyQt6 import QtCore  # pylint: disable=import-error
        except Exception as err:
            # Degrade to the untranslated daemon-mode path. This used to
            # os._exit(0) -- killing the whole process (from any thread,
            # skipping buffers and cleanup) the first time anything asked
            # for a translated string in an embedding that never cleared
            # state.enableGUI. bitmessagemain still refuses to start a
            # GUI without PyQt with a proper error (bitmessagemain.py).
            print('PyBitmessage requires PyQt unless you want to run it as a daemon'
                  ' and interact with it using the API.'
                  ' You can download PyQt from http://www.riverbankcomputing.com/software/pyqt/download'
                  ' or by searching Google for \'PyQt Download\'.'
                  ' If you want to run in daemon mode, see https://bitmessage.org/wiki/Daemon')
            print('Error message:', err)
        else:
            # QCoreApplication, not QApplication: this shim is imported by
            # daemon modules, and the base class needs no QtWidgets.
            if n is None:
                return TranslatedString(
                    QtCore.QCoreApplication.translate(context, text))
            return TranslatedString(
                QtCore.QCoreApplication.translate(context, text, None, n))
    if '%' in text:
        return translateClass(context, text.replace('%', '', 1))
    return text
