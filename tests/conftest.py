import pytest
from pdfkit import report


@pytest.fixture
def pdf():
    """Three short sections and a table over two pages, with values that YAML could misread."""
    d = report([(1, "1", "Purpose"), (2, "1.1", "Risks: known & unknown"), (1, "2", "Treatments")])
    rows = [["Name", "Value"]] + [[f"yes: {n}", "#5" if n % 2 else "null"] for n in range(30)]
    d.page().grid([72, 250, 450], [80 + 20 * k for k in range(32)], rows)
    return d.build()
