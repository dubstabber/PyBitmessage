"""
Characterization of how ``SafeHTMLParser.add_if_acceptable`` emits a tag.

``add_if_acceptable`` does not take the kind of tag as an argument. It
inspects the **calling frame's function name** to decide where the slash
goes: ``handle_endtag`` produces ``</b>``, ``handle_startendtag`` produces
``<br/>``, anything else produces a plain ``<b>``. That makes the emitted
markup depend on a stack walk, and it is the reason this file exists --
these tests pin the current, verified-correct output so the walk itself can
be made cheaper (``inspect.stack()`` reads source context for *every* frame,
which costs seconds of GUI-thread time on a large message) without changing
a byte of what the sanitiser produces.

They are a safety net for behaviour being preserved, not a red-green cycle:
they pass before the change and must still pass after it.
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
        "safehtmlparser_tag_emission", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SafeHTMLParser = _load().SafeHTMLParser


def sanitise(document):
    """Run one document through a fresh parser, return the sanitised HTML"""
    parser = SafeHTMLParser()
    parser.reset()
    parser.reset_safe()
    parser.feed(document)
    parser.close()
    return parser.sanitised


class TestTagEmission:
    """Each of the three call paths puts the slash in the right place"""

    def test_start_tag_has_no_slash(self):
        """handle_starttag -> <b>"""
        assert sanitise("<b>x") == "<b>x"

    def test_end_tag_has_a_leading_slash(self):
        """handle_endtag -> </b>"""
        assert sanitise("</b>") == "</b>"

    def test_self_closing_tag_has_a_trailing_slash(self):
        """handle_startendtag -> <br/>"""
        assert sanitise("<br/>") == "<br/>"

    def test_start_tag_keeps_its_attributes(self):
        """Attributes are emitted for a start tag"""
        assert sanitise('<a href="http://example.com/">x</a>') \
            == '<a href="http://example.com/">x</a>'

    def test_self_closing_tag_keeps_its_attributes(self):
        """...and for a self-closing one, with the slash after them"""
        assert sanitise('<br class="x"/>') == '<br class="x"/>'

    def test_self_closing_img_still_obeys_the_src_rules(self):
        """
        The slash placement is independent of the src sanitisation: with
        pictures disallowed the src is emptied but the tag shape is kept.
        """
        assert sanitise('<img src="data:image/png,x"/>') == '<img src=""/>'

    def test_end_tag_emits_no_attributes(self):
        """An end tag never carries attributes"""
        assert sanitise("<b>x</b>") == "<b>x</b>"

    @pytest.mark.parametrize("document", [
        "<div><p>one</p><p>two</p></div>",
        "<ul><li>a</li><li>b</li></ul>",
        "<b><i>nested</i></b>",
        "<p>text<br/>more text</p>",
        "<table><tr><td>c1</td><td>c2</td></tr></table>",
    ])
    def test_documents_round_trip_unchanged(self, document):
        """Whole documents of acceptable markup are reproduced verbatim"""
        assert sanitise(document) == document

    def test_unacceptable_tags_are_dropped_in_every_position(self):
        """The caller-name logic never resurrects a disallowed element"""
        assert sanitise("<script>x</script>") == "x"
        assert sanitise("<iframe/>") == ""
        assert sanitise("</iframe>") == ""


class TestCallerDetectionDepth:
    """Pin the frame *depth*: it is the immediate caller that is inspected"""

    def test_direct_call_emits_a_plain_start_tag(self):
        """
        Called from anywhere that is not handle_endtag/handle_startendtag,
        the tag comes out as a plain start tag. This is what breaks if the
        stack walk ever looks at the wrong frame.
        """
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()
        parser.add_if_acceptable("b", [("class", "x")])
        assert parser.sanitised == '<b class="x">'

    def test_direct_call_without_attributes(self):
        """Same, with attrs left at the default"""
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()
        parser.add_if_acceptable("b")
        assert parser.sanitised == "<b>"

    def test_direct_call_from_a_helper_named_handle_endtag(self):
        """
        The decision really is made on the caller's *name*: a local function
        called handle_endtag produces a closing tag even though it is not
        the parser's method.
        """
        parser = SafeHTMLParser()
        parser.reset()
        parser.reset_safe()

        def handle_endtag():
            parser.add_if_acceptable("b")

        handle_endtag()
        assert parser.sanitised == "</b>"
