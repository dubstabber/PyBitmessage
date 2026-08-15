"""Subclass of html.parser.HTMLParser for MessageView widget"""

import inspect
import re
from html import escape
from html.parser import HTMLParser
from urllib.parse import quote_plus, urlparse


class SafeHTMLParser(HTMLParser):
    """HTML parser with sanitisation"""
    # from html5lib.sanitiser
    acceptable_elements = (
        'a', 'abbr', 'acronym', 'address', 'area',
        'article', 'aside', 'audio', 'b', 'big', 'blockquote', 'br', 'button',
        'canvas', 'caption', 'center', 'cite', 'code', 'col', 'colgroup',
        'command', 'datagrid', 'datalist', 'dd', 'del', 'details', 'dfn',
        'dialog', 'dir', 'div', 'dl', 'dt', 'em', 'event-source', 'fieldset',
        'figcaption', 'figure', 'footer', 'font', 'header', 'h1',
        'h2', 'h3', 'h4', 'h5', 'h6', 'hr', 'i', 'img', 'ins',
        'keygen', 'kbd', 'label', 'legend', 'li', 'm', 'map', 'menu', 'meter',
        'multicol', 'nav', 'nextid', 'ol', 'output', 'optgroup', 'option',
        'p', 'pre', 'progress', 'q', 's', 'samp', 'section', 'select',
        'small', 'sound', 'source', 'spacer', 'span', 'strike', 'strong',
        'sub', 'sup', 'table', 'tbody', 'td', 'textarea', 'time', 'tfoot',
        'th', 'thead', 'tr', 'tt', 'u', 'ul', 'var', 'video'
    )
    replaces_pre = (
        ("&", "&amp;"), ("\"", "&quot;"), ("<", "&lt;"), (">", "&gt;"))
    replaces_post = (
        ("\n", "<br/>"), ("\t", "&nbsp;&nbsp;&nbsp;&nbsp;"),
        ("  ", "&nbsp; "), ("  ", "&nbsp; "), ("<br/> ", "<br/>&nbsp;"))
    src_schemes = ["data"]
    # uriregex1 = re.compile(
    #     r'(?i)\b((?:(https?|ftp|bitcoin):(?:/{1,3}|[a-z0-9%])'
    #     r'|www\d{0,3}[.]|[a-z0-9.\-]+[.][a-z]{2,4}/)'
    #     r'(?:[^\s()<>]+|\(([^\s()<>]+|(\([^\s()<>]+\)))*\))'
    #     r'+(?:\(([^\s()<>]+|(\([^\s()<>]+\)))*\)|[^\s`!()\[\]{};:\'".,<>?]))')
    uriregex1 = re.compile(
        r'((https?|ftp|bitcoin):(?:/{1,3}|[a-z0-9%])'
        r'(?:[a-zA-Z]|[0-9]|[$-_@.&+#]|[!*\(\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+)'
    )
    uriregex2 = re.compile(r'<a href="([^"]+)&amp;')
    emailregex = re.compile(
        r'\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b')
    #: A tag someone actually wrote, as opposed to one HTMLParser salvaged
    #: from noise. HTMLParser is deliberately lenient -- it is built for
    #: real-world broken HTML -- so ``<u |x`7m_(rIQ6vm} ... >`` reaches
    #: handle_starttag as a ``<u>`` with junk attributes.
    wellformedtag = re.compile(
        r'''^</?[a-zA-Z][a-zA-Z0-9]*
            (?:\s+[a-zA-Z_:][-\w:.]*
               (?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'<>`]+))?)*
            \s*/?>$''', re.VERBOSE)
    #: One well-formed tag per this many characters, below which a body is
    #: treated as text that happens to contain a tag-shaped substring.
    markup_density = 4096

    @staticmethod
    def replace_pre(text):
        """Perform substring replacement before regex replacements"""
        for a in SafeHTMLParser.replaces_pre:
            text = text.replace(*a)
        return text

    @staticmethod
    def replace_post(text):
        """Perform substring replacement after regex replacements"""
        for a in SafeHTMLParser.replaces_post:
            text = text.replace(*a)
        if len(text) > 1 and text[0] == " ":
            text = "&nbsp;" + text[1:]
        return text

    def __init__(self, *args, **kwargs):
        # Python 3's HTMLParser defaults to convert_charrefs=True, which
        # resolves character references and hands the result to
        # handle_data() -- so "&lt;img src=x&gt;" would arrive as the
        # literal text "<img src=x>" and handle_data() would append it to
        # the sanitised output verbatim, reconstructing exactly the markup
        # this class exists to strip. The Python 2 parser routed references
        # to handle_charref()/handle_entityref() instead, which re-emit them
        # still escaped. Keep that behaviour: it is what makes the
        # sanitisation sound.
        kwargs['convert_charrefs'] = False
        HTMLParser.__init__(self, *args, **kwargs)
        self.reset()
        self.reset_safe()
        self.has_html = None
        self.allow_picture = None

    def reset_safe(self):
        """Reset runtime variables specific to this class"""
        self.elements = set()
        self.raw = ""
        self.sanitised = ""
        self.has_html = False
        self.allow_picture = False
        self.allow_external_src = False
        self.markup_count = 0
        self.opened_elements = set()
        self.matched_pair = False

    @staticmethod
    def _caller_name():
        """
        Name of the function two frames up, i.e. whoever called the method
        that calls this.

        ``inspect.stack()`` returns the same name, but builds a record for
        *every* frame on the stack and reads the source context of each --
        seconds of blocked GUI thread across the two lookups this class does
        per tag (measured: 3.3s for an 8000-tag message). Walking the one
        frame we need is the identical answer at 1/1000th the cost.
        """
        return inspect.currentframe().f_back.f_back.f_code.co_name

    def add_if_acceptable(self, tag, attrs=None):
        """Add tag if it passes sanitisation"""
        if tag not in self.acceptable_elements:
            return
        self.sanitised += "<"
        if self._caller_name() == "handle_endtag":
            self.sanitised += "/"
        self.sanitised += tag
        if attrs is not None:
            for attr, val in attrs:
                if tag == "img" and attr == "src" and not self.allow_picture:
                    val = ""
                elif attr == "src" and not self.allow_external_src:
                    url = urlparse(val)
                    if url.scheme not in self.src_schemes:
                        val = ""
                self.sanitised += " " + quote_plus(attr)
                if val is not None:
                    # Escape on emit. HTMLParser resolves the entities in an
                    # attribute value before handing it over, so an unescaped
                    # value can close its own quote and inject a sibling tag
                    # that never passes the src rules above -- e.g.
                    #   <b class="&quot;&gt;&lt;img src=&quot;http://x&quot;&gt;">
                    # used to sanitise to a live external <img>.
                    self.sanitised += "=\"" + escape(val, quote=True) + "\""
        if self._caller_name() == "handle_startendtag":
            self.sanitised += "/"
        self.sanitised += ">"

    def _count_markup(self, tag):
        """Record a tag that is plausibly markup rather than noise."""
        if tag in self.acceptable_elements and self.wellformedtag.match(
                self.get_starttag_text() or ''):
            self.markup_count += 1
            return True
        return False

    def handle_starttag(self, tag, attrs):
        if self._count_markup(tag):
            self.opened_elements.add(tag)
        self.add_if_acceptable(tag, attrs)

    def handle_endtag(self, tag):
        if tag in self.opened_elements:
            # A matched open/close pair is the strongest signal that a human
            # wrote markup: random text has to produce both `<p>` and a
            # later `</p>` to fake it.
            self.matched_pair = True
        self.add_if_acceptable(tag)

    def handle_startendtag(self, tag, attrs):
        self._count_markup(tag)
        self.add_if_acceptable(tag, attrs)

    def handle_data(self, data):
        self.sanitised += data

    def handle_charref(self, name):
        self.sanitised += "&#" + name + ";"

    def handle_entityref(self, name):
        self.sanitised += "&" + name + ";"

    def feed(self, data):
        if isinstance(data, (bytes, bytearray, memoryview)):
            # Python 2 always decoded here. The daemon hands message bodies
            # over as str now, so only a stray bytes needs decoding, and
            # 'replace' covers what used to be the UnicodeDecodeError retry
            # (a strict decode that succeeds gives the same result).
            data = data.decode('utf-8', 'replace')
        HTMLParser.feed(self, data)
        tmp = SafeHTMLParser.replace_pre(data)
        tmp = self.uriregex1.sub(r'<a href="\1">\1</a>', tmp)
        tmp = self.uriregex2.sub(r'<a href="\1&', tmp)
        tmp = self.emailregex.sub(r'<a href="mailto:\1">\1</a>', tmp)
        tmp = SafeHTMLParser.replace_post(tmp)
        self.raw += tmp

    def is_html(self, text=None, allow_picture=False):
        """
        Decide whether *text* should be rendered as HTML.

        Not simply "contains a tag". This return value controls whether a
        message body goes through the rich-text engine, so a false positive
        reflows a plain-text message, swallows anything tag-shaped and turns
        fragments into links -- which is what a real node did to a 170 KB
        chan message of random printable ASCII.

        The cause there is statistical, not logical: with ~96 printable
        characters the sequence ``<p>`` occurs by chance roughly once per
        885 K characters, and there are ~20 acceptable elements with
        two- or three-character names, so a body that large is *expected*
        to contain several syntactically perfect tags. That message
        contained exactly one ``<p>``.

        So the test is markup *structure and density*:

        * a matched open/close pair of an acceptable element -- random text
          essentially never produces both ``<p>`` and a later ``</p>``; or
        * at least one well-formed tag per :attr:`markup_density`
          characters, which keeps short ordinary messages and void-element
          bodies like ``one<br/>two`` working.

        Either alone would be wrong: density alone loses 15 KB of prose
        wrapped in a single tag pair, and the pair rule alone loses
        ``<br/>``-only bodies.
        """
        if text:
            self.reset()
            self.reset_safe()
            self.allow_picture = allow_picture
            self.feed(text)
            self.close()
            self.has_html = bool(
                self.matched_pair
                or self.markup_count >= max(
                    1, len(text) // self.markup_density))
        return self.has_html
