import sys
import types

import pytest


@pytest.fixture
def weasyprint(monkeypatch):
    """A recording stand-in for WeasyPrint, which needs Pango and is absent here."""

    class URLFetcher:
        def __init__(self, *args, fail_on_errors=False, **kwargs):
            self.fail_on_errors = fail_on_errors

        def fetch(self, url, headers=None):
            raise AssertionError("the real fetcher must be overridden")

    class FatalURLFetchingError(BaseException):
        pass

    class HTML:
        calls = []
        error = None

        def __init__(self, *args, **kwargs):
            self.args, self.kwargs = args, kwargs
            HTML.calls.append(self)

        def write_pdf(self):
            if HTML.error:
                raise HTML.error
            return b"%PDF-recorded"

    urls = types.ModuleType("weasyprint.urls")
    urls.URLFetcher = URLFetcher
    urls.FatalURLFetchingError = FatalURLFetchingError
    module = types.ModuleType("weasyprint")
    module.HTML = HTML
    module.urls = urls
    monkeypatch.setitem(sys.modules, "weasyprint", module)
    monkeypatch.setitem(sys.modules, "weasyprint.urls", urls)
    return types.SimpleNamespace(
        HTML=HTML, URLFetcher=URLFetcher, Fatal=FatalURLFetchingError
    )


def test_write_pdf_gives_html_as_a_string_without_a_base_url(renderers, weasyprint):
    assert renderers._write_pdf("<p>x</p>") == b"%PDF-recorded"
    [call] = weasyprint.HTML.calls
    assert call.args == ()
    assert call.kwargs["string"] == "<p>x</p>"
    assert "base_url" not in call.kwargs
    assert "filename" not in call.kwargs and "url" not in call.kwargs


def test_write_pdf_passes_a_strict_fetcher_that_refuses_every_url(
    renderers, weasyprint
):
    renderers._write_pdf("<p>x</p>")
    [call] = weasyprint.HTML.calls
    fetcher = call.kwargs["url_fetcher"]
    assert isinstance(fetcher, weasyprint.URLFetcher)
    assert type(fetcher) is not weasyprint.URLFetcher
    assert fetcher.fail_on_errors is True
    for url in ("http://example.test/x", "file:///etc/passwd"):
        with pytest.raises(Exception):
            fetcher.fetch(url)


def test_a_refused_fetch_fails_the_render_as_an_ordinary_error(renderers, weasyprint):
    # WeasyPrint's fatal fetch error is a BaseException; jobs only catch Exception.
    weasyprint.HTML.error = weasyprint.Fatal('Error fetching "http://x.test/"')
    with pytest.raises(ValueError, match="may not load"):
        renderers._write_pdf("<p>x</p>")
