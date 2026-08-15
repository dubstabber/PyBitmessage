"""
Sanitisation guarantees of ``bitmessageqt.safehtmlparser.SafeHTMLParser``.

This class is the only thing standing between an untrusted message body and
the rich-text engine that renders it, so its output is security-relevant
rather than cosmetic. The tests here pin four properties:

* **Character references stay escaped.** Python 3's ``HTMLParser`` defaults to
  ``convert_charrefs=True``, which resolves references and delivers the result
  to ``handle_data()`` -- which appends it verbatim -- so ``&lt;img src=x&gt;``
  would be reconstructed as live markup. The parser forces the flag off.
* **Attribute values are escaped on emit.** ``HTMLParser`` hands back attribute
  values with entities already resolved, so a value that contains a quote can
  close its own attribute and inject a sibling tag that never passes the
  ``src`` checks.
* **Attribute *names* are percent-encoded.** ``quote_plus`` on the name is the
  other half of that same breakout surface, and it is load-bearing: without it
  a name containing a quote would close the attribute it sits in.
* **An undecodable body renders instead of raising.** Message bodies are
  network-controlled, and this decode sits in the render path, where an
  exception is either swallowed (blank cell) or aborts the interpreter,
  depending on whether a ``sys.excepthook`` happens to be installed.

The module imports nothing but the standard library -- no Qt, no siblings --
so it is loaded straight from its path. That deliberately avoids executing
``bitmessageqt/__init__.py`` (a Qt import), keeping these tests runnable in
the headless suite.
"""
import importlib.util
import os

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
MODULE_PATH = os.path.join(
    REPO_ROOT, "src", "bitmessageqt", "safehtmlparser.py")


def _load():
    """Load safehtmlparser.py without importing the bitmessageqt package"""
    spec = importlib.util.spec_from_file_location(
        "safehtmlparser_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SafeHTMLParser = _load().SafeHTMLParser


def sanitise(document, allow_picture=False):
    """Run one document through a fresh parser, return the sanitised HTML"""
    parser = SafeHTMLParser()
    parser.reset()
    parser.reset_safe()
    parser.allow_picture = allow_picture
    parser.feed(document)
    parser.close()
    return parser.sanitised


class TestCharacterReferences:
    """Escaped markup must not come back to life (convert_charrefs=False)"""

    def test_parser_does_not_convert_charrefs(self):
        """The flag the sanitisation depends on is off"""
        assert SafeHTMLParser().convert_charrefs is False

    def test_escaped_tag_stays_escaped(self):
        """&lt;script&gt; must not become <script>"""
        out = sanitise("&lt;script&gt;alert(1)&lt;/script&gt;")
        assert "<script" not in out
        assert "&lt;" in out

    def test_escaped_image_is_not_reconstructed(self):
        """The remote-content case: an escaped <img> must stay inert"""
        out = sanitise("&lt;img src=&quot;http://evil.example/x.png&quot;&gt;")
        assert "<img" not in out
        assert "http://evil.example/x.png" in out  # as text, not as a src

    def test_numeric_charref_stays_escaped(self):
        """Numeric references are re-emitted, not resolved"""
        out = sanitise("&#60;img src=x&#62;")
        assert "<img" not in out
        assert "&#60;" in out

    def test_escaped_markup_does_not_set_has_html(self):
        """Escaped tags are text, so they must not trigger the HTML toggle"""
        parser = SafeHTMLParser()
        assert parser.is_html("&lt;b&gt;not bold&lt;/b&gt;") is False


class TestAttributeValueEscaping:
    """A value must not be able to close its own quote (pre-existing bypass)"""

    # HTMLParser resolves the entities in an attribute value, so this arrives
    # at add_if_acceptable() as:  "><img src="http://evil.example/beacon.png">
    BREAKOUT = (
        '<b class="&quot;&gt;&lt;img'
        ' src=&quot;http://evil.example/beacon.png&quot;&gt;">hi</b>'
    )

    def test_quote_breakout_cannot_inject_a_tag(self):
        """The injected <img> must not survive as markup"""
        out = sanitise(self.BREAKOUT, allow_picture=False)
        assert "<img" not in out
        assert 'src="http://evil.example/beacon.png"' not in out

    def test_quote_breakout_value_stays_inside_its_attribute(self):
        """...and its text is escaped back into the value it came from"""
        out = sanitise(self.BREAKOUT, allow_picture=False)
        assert out.count('"') == 2  # exactly the quotes around class=
        assert "&lt;img" in out

    def test_quote_breakout_cannot_bypass_allow_picture(self):
        """The bypass mattered because it skipped the src checks entirely"""
        out = sanitise(self.BREAKOUT, allow_picture=True)
        assert "<img" not in out

    @pytest.mark.parametrize("raw,escaped", [
        ("&amp;", "&amp;"),
        ("&lt;", "&lt;"),
        ("&gt;", "&gt;"),
        ("&quot;", "&quot;"),
    ])
    def test_special_characters_are_escaped(self, raw, escaped):
        """&, <, > and " in a value are all escaped on emit"""
        out = sanitise('<b class="x%sy">t</b>' % raw)
        assert 'class="x%sy"' % escaped in out

    def test_url_query_ampersand_stays_valid_html(self):
        """A bare & in a URL is re-escaped, which renders identically"""
        out = sanitise('<a href="http://example.com/?a=1&amp;b=2">x</a>')
        assert 'href="http://example.com/?a=1&amp;b=2"' in out


class TestOrdinaryMarkupIsUnaffected:
    """Blast radius: normal messages must render exactly as before"""

    @pytest.mark.parametrize("document", [
        '<a href="http://example.com/page">click</a>',
        '<b>bold</b> and <i>italic</i>',
        '<div class="quote"><p>hello</p></div>',
        '<font color="#ff0000">red</font>',
        '<table><tr><td>cell</td></tr></table>',
        '<br/>',
    ])
    def test_plain_documents_round_trip_unchanged(self, document):
        """Values without special characters pass through untouched"""
        assert sanitise(document) == document

    def test_data_uri_image_survives(self):
        """base64 data: URIs contain no escapable characters"""
        document = (
            '<img src="data:image/gif;base64,'
            'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7">')
        assert sanitise(document, allow_picture=True) == document

    def test_unacceptable_element_still_dropped(self):
        """The allowlist is untouched by the escaping change"""
        out = sanitise('<iframe src="http://evil.example/">text</iframe>')
        assert "iframe" not in out
        assert "text" in out

    def test_remote_image_src_still_stripped(self):
        """The existing src rules still apply"""
        out = sanitise('<img src="http://evil.example/x.png">')
        assert out == '<img src="">'

    def test_external_src_still_stripped_on_non_images(self):
        """Non-img elements only keep a src with an allowed scheme"""
        assert sanitise('<video src="http://evil.example/x.mp4">') \
            == '<video src="">'
        assert sanitise('<video src="data:video/mp4,AAAA">') \
            == '<video src="data:video/mp4,AAAA">'


class TestUndecodableBody:
    """
    A message body arrives from the network, so its bytes are attacker-
    chosen. ``feed()`` decodes with ``errors='replace'``; ``strict`` would
    raise ``UnicodeDecodeError`` from inside ``MessageView.setContent`` --
    i.e. on the render path, where Contract 1.10 says an exception either
    aborts the interpreter or is swallowed into a blank message.
    """

    # 0xe9 is latin-1 'e-acute': a lone continuation byte, invalid UTF-8.
    LATIN1 = b'caf\xe9'

    def test_invalid_utf8_does_not_raise(self):
        """The guard itself: rendering must survive a bad byte"""
        assert sanitise(self.LATIN1) == 'caf�'

    def test_invalid_byte_becomes_the_replacement_character(self):
        """
        U+FFFD, not a silent drop -- 'ignore' would also stop the raise but
        would delete the byte, so this is what distinguishes the two.
        """
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()
        parser.feed(self.LATIN1)
        parser.close()
        assert parser.raw == 'caf�'

    @pytest.mark.parametrize("raw,expected", [
        (b'caf\xe9', 'caf�'),
        (b'\x80leading', '�leading'),
        (b'trailing\xff', 'trailing�'),
        (b'\xff\xfe', '��'),
    ])
    def test_every_invalid_shape_is_replaced(self, raw, expected):
        """Leading, trailing and repeated bad bytes all decode"""
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()
        parser.feed(raw)
        parser.close()
        assert parser.raw == expected

    def test_valid_utf8_bytes_still_decode(self):
        """The replace fallback must not mangle a well-formed body"""
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()
        parser.feed('café'.encode('utf-8'))
        parser.close()
        assert parser.raw == 'café'

    def test_str_body_passes_through_undisturbed(self):
        """The daemon hands over str; it must not be re-decoded"""
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()
        parser.feed('café')
        parser.close()
        assert parser.raw == 'café'

    def test_markup_around_an_invalid_byte_still_sanitises(self):
        """A bad byte must not derail the sanitisation of the rest"""
        out = sanitise(b'<b>caf\xe9</b><script>x</script>')
        assert '<b>' in out
        assert '<script' not in out


class TestAttributeNameQuoting:
    """
    ``quote_plus`` on the attribute *name* is the other half of the
    breakout surface that escaping values closed. Pinned so it cannot be
    "simplified" away: without it these names reach the output raw.
    """

    @pytest.mark.parametrize("name,encoded", [
        ('a<b', 'a%3Cb'),
        ('a"b', 'a%22b'),
        ("a'b", 'a%27b'),
        ('a&b', 'a%26b'),
        ('a%b', 'a%25b'),
        ('a+b', 'a%2Bb'),
        ('a\\b', 'a%5Cb'),
        ('café', 'caf%C3%A9'),
    ])
    def test_special_characters_in_a_name_are_percent_encoded(
            self, name, encoded):
        """Every character that could break out of the tag is encoded"""
        out = sanitise('<b %s="2">x</b>' % name)
        assert out == '<b %s="2">x</b>' % encoded

    def test_a_quote_in_a_name_cannot_close_the_attribute(self):
        """The sharp case: a bare " in a name would end the quoting run"""
        out = sanitise('<b a"b="2">x</b>')
        assert out.count('"') == 2      # only the pair around the value
        assert 'a%22b' in out

    # 'src' is deliberately absent: it is not an ordinary name here, it is
    # emptied by the external-source rule (covered above), which would make
    # this test assert the wrong thing for the wrong reason.
    @pytest.mark.parametrize("name", [
        'href', 'class', 'color', 'align', 'data-x', 'my_attr',
    ])
    def test_ordinary_names_are_untouched(self, name):
        """Blast radius: normal attribute names pass through unchanged"""
        out = sanitise('<b %s="2">x</b>' % name)
        assert out == '<b %s="2">x</b>' % name


class TestHtmlDetectionAgainstNoise:
    """
    ``is_html()`` decides whether a message body is *rendered as HTML*, so a
    false positive mangles a plain-text message: it reflows the text,
    swallows anything that parses as a tag, and turns fragments into links.

    Reported from a running node. A 170 KB chan message of uniformly random
    printable ASCII was rendered as HTML with a "Click here to disable HTML"
    banner. The cause is statistical rather than logical: with ~96 printable
    characters, the literal three-byte sequence ``<p>`` appears by chance
    about once every 885 K characters, and there are ~20 acceptable elements
    with short names, so a message that large is *expected* to contain
    several perfectly well-formed tags. Measured on the reported message:
    exactly one ``<p>``, in 170 084 characters.

    That makes "contains a tag" useless on its own at this size. Markup
    *density* and *structure* are the discriminators, so a body counts as
    HTML when it has either a matched open/close pair -- which random text
    essentially never produces, needing both ``<p>`` and a later ``</p>`` --
    or at least one well-formed tag per 4 KB.

    This is upstream behaviour, not a port regression: the detection logic
    is byte-identical at the pre-port commit ``d21abde``.
    """

    @staticmethod
    def detect(text):
        return SafeHTMLParser().is_html(text)

    def test_real_html_is_still_detected(self):
        """The half that must not regress. Losing HTML rendering is worse
        than the false positive being fixed."""
        for markup in (
                "<p>Hello <b>world</b></p>",
                "<html><body><p>Newsletter</p></body></html>",
                'Click <a href="https://example.com">here</a>',
                "Line one<br/>Line two",
                '<div class="x" id="y"><span>text</span></div>',
                "<b>bold</b> and <i>italic</i>",
                "<table><tr><td>cell</td></tr></table>",
                '<img src="data:image/png;base64,AAA" alt="x">',
                "use <code> in your post",
        ):
            assert self.detect(markup), markup

    def test_a_long_body_with_one_matched_pair_is_html(self):
        """
        A density floor alone would lose this: 15 KB of prose wrapped in a
        single tag pair is only 2 tags. The matched pair carries it.
        """
        assert self.detect("<p>" + ("word " * 3000) + "</p>")
        assert self.detect("<p>a</p>" + ("filler text " * 20000))

    def test_one_stray_tag_in_a_huge_body_is_not_html(self):
        """
        The reported case, reconstructed deterministically rather than with
        random data so it cannot flake: one well-formed ``<p>`` adrift in
        170 KB of text that is not markup.
        """
        body = ("x" * 85000) + "<p>" + ("y" * 85000)
        assert len(body) == 170003
        assert not self.detect(body)

    def test_a_short_body_with_one_tag_is_still_html(self):
        """The floor must not punish ordinary short messages."""
        assert self.detect("hi <br/> there")
        assert self.detect("a" * 2000 + "<br/>")

    def test_malformed_tag_like_noise_is_not_html(self):
        """
        HTMLParser is deliberately lenient -- ``<u ...garbage... >`` parses
        as a ``<u>`` with junk attributes. Only well-formed tags count.
        """
        assert not self.detect("<u|x`7m_(rIQ6vm} noise <K*Sc$ more noise >")

    def test_plain_text_is_not_html(self):
        for text in (
                "Hello everyone, this is a plain text message.",
                "a < b and c > d",
                "5 < 6 and 7 > 3",
                "<3 love it",
                "Contact me at <someone@example.com> please",
        ):
            assert not self.detect(text), text
