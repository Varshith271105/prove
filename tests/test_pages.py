"""Page images are asked for many at once; drawing them must never take one away from another reader."""
from concurrent.futures import ProcessPoolExecutor

import pymupdf

from prove.export import pages


def test_concurrent_drawing_keeps_every_page(tmp_path):
    document = pymupdf.open()
    for i in range(12):
        document.new_page().insert_text((72, 72), f"page {i}")
    document.save(tmp_path / "final_paper.pdf")
    with ProcessPoolExecutor(6) as pool:
        assert list(pool.map(pages, [tmp_path] * 6)) == [12] * 6
    assert len(list((tmp_path / "pages").glob("page-*.png"))) == 12
    assert not list((tmp_path / "pages").glob("*.part"))
