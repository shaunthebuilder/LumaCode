"""LibreOffice never stays open after a conversion that took too long."""
import subprocess
import time

import pytest
from docx import Document

from lumacode.office import deck, xlsx_calc


@pytest.mark.skipif(not xlsx_calc.soffice(), reason="LibreOffice isn't installed")
def test_a_conversion_that_takes_too_long_leaves_nothing_open(tmp_path):
    d = Document()
    d.add_paragraph("Words.")
    d.save(tmp_path / "a.docx")
    with pytest.raises(ValueError, match="timed out"):
        deck.render("a.docx", str(tmp_path), timeout=0.3)
    time.sleep(1)
    running = subprocess.run(["/bin/ps", "-axo", "command"], capture_output=True, text=True).stdout
    assert not [x for x in running.splitlines() if "soffice" in x and str(tmp_path) in x]
