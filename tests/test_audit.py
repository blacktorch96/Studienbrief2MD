from converter import audit_page_text_coverage, _cluster_pages


def test_laufender_titel_wird_zu_einer_notiz_verdichtet():
    pages = [(p, ["verkehr"], [], 50) for p in (10, 11, 12)] + [(30, ["einzelwort"], [], 50)]
    warnings, running, in_image = audit_page_text_coverage(pages)
    assert running == [("verkehr", [10, 11, 12])]
    assert warnings == [(30, ["einzelwort"])]
    assert in_image == []


def test_boilerplate_woerter_werden_ausgeblendet():
    pages = [(1, ["kostenrechnung"], [], 50)]
    warnings, running, _ = audit_page_text_coverage(pages, {"Kostenrechnung", "WS 2025/26"})
    assert warnings == [] and running == []


def test_woerter_im_bild_werden_getrennt_gemeldet():
    warnings, _, in_image = audit_page_text_coverage([(5, [], ["organigramm"], 40)])
    assert warnings == []
    assert in_image == [(5, ["organigramm"])]


def test_seiten_cluster_mit_luecke():
    assert _cluster_pages([1, 2, 3, 20, 21]) == [[1, 2, 3], [20, 21]]
