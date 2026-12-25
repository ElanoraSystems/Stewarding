import socket
import threading

import pytest
from sqlalchemy import select

from app.models import AuditLog

from .helpers import MGR, STEWARD, SUP, SUP_RB
from .test_traceability import food, receive

PRINTERS = "/api/label-printers"


class FakePrinter:
    """A printer's raw port: collects whatever a client sends."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.received: list[bytes] = []
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            with connection:
                data = b""
                while chunk := connection.recv(65536):
                    data += chunk
                self.received.append(data)

    def close(self):
        self.server.close()

    @property
    def text(self) -> str:
        for _ in range(50):
            if self.received:
                break
            threading.Event().wait(0.05)
        return b"".join(self.received).decode()


@pytest.fixture
def printer(monkeypatch):
    fake = FakePrinter()
    allow = lambda host, port: ["127.0.0.1"]  # noqa: E731 - the stand-in printer listens on this computer
    monkeypatch.setattr("app.api.label_printers.private_addresses", allow)
    monkeypatch.setattr("app.services.printers.private_addresses", allow)
    yield fake
    fake.close()


def add(client, h, host="192.168.1.50", name="Butchery Zebra", **over):
    return client.post(PRINTERS, headers=h, json={"name": name, "host": host, "port": 9100, "dpi": 203, **over})


def test_a_printer_must_be_on_the_private_network(client, login, db, clock):
    m = login(MGR)
    for host in ("127.0.0.1", "169.254.169.254", "8.8.8.8", "0.0.0.0"):
        refused = add(client, m, host=host)
        assert refused.status_code == 400, host
    assert add(client, m, host="not a host!!").status_code == 422
    assert add(client, m, host="printer.invalid").status_code == 400
    for n, host in enumerate(("192.168.1.50", "10.0.0.9", "172.16.4.2")):
        assert add(client, m, host=host, name=f"Printer {n}").status_code == 201
    assert add(client, m, host="192.168.1.51", name="printer 0").status_code == 409                # names are unique


def test_only_managers_set_printers_up_and_others_never_see_the_address(client, login, db, clock):
    m, sup = login(MGR), login(SUP)
    assert add(client, sup).status_code == 403
    made = add(client, m).json()
    assert made["host"] == "192.168.1.50" and made["port"] == 9100
    seen = client.get(PRINTERS, headers=sup).json()
    assert [p["name"] for p in seen] == ["Butchery Zebra"] and "host" not in seen[0]
    assert client.get(PRINTERS, headers=login(STEWARD)).status_code == 403
    client.put(f"{PRINTERS}/{made['id']}", headers=m, json={"name": "Butchery Zebra", "host": "192.168.1.50", "port": 9100, "dpi": 300, "active": False})
    assert client.get(PRINTERS, headers=sup).json() == []                                           # a switched-off printer is hidden from them
    assert client.get(PRINTERS, headers=m).json()[0]["dpi"] == 300
    assert client.put(f"{PRINTERS}/{made['id']}", headers=sup, json={"name": "x1", "host": "192.168.1.9"}).status_code == 403
    assert client.delete(f"{PRINTERS}/{made['id']}", headers=sup).status_code == 403
    assert client.delete(f"{PRINTERS}/{made['id']}", headers=m).status_code == 200


def test_labels_go_straight_to_the_printer_as_zpl(client, login, db, clock, printer):
    m, sup = login(MGR), login(SUP)
    item = food(client, m)
    lot = receive(client, sup, db, item).json()
    zebra = add(client, m, host="192.168.1.50", name="Receiving Zebra", dpi=300).json()
    client.put(f"{PRINTERS}/{zebra['id']}", headers=m, json={"name": "Receiving Zebra", "host": "192.168.1.50", "port": printer.port, "dpi": 300})
    sent = client.post(f"{PRINTERS}/print", headers=sup, json={"printer_id": zebra["id"], "lot_ids": [lot["id"]], "copies": 2})
    assert sent.status_code == 200 and sent.json() == {"printed": 2, "printer": "Receiving Zebra"}
    text = printer.text
    assert text.count("^XA") == 2 and text.count("^XZ") == 2 and "^PW886" in text and lot["code"] in text and "Chicken breast" in text and "Received" in text
    assert db.scalar(select(AuditLog).where(AuditLog.action == "label.print")) is not None
    assert client.post(f"{PRINTERS}/{zebra['id']}/test", headers=m).json() == {"printed": 1}
    assert "TEST-0001" in printer.text
    assert client.post(f"{PRINTERS}/{zebra['id']}/test", headers=sup).status_code == 403


def test_printing_respects_who_may_see_the_lot_how_many_and_whether_the_printer_answers(client, login, db, clock, printer):
    m, sup = login(MGR), login(SUP)
    item = food(client, m)
    lot = receive(client, sup, db, item).json()
    zebra = add(client, m, name="Zebra A").json()
    client.put(f"{PRINTERS}/{zebra['id']}", headers=m, json={"name": "Zebra A", "host": "192.168.1.50", "port": printer.port})
    send = lambda who, **over: client.post(f"{PRINTERS}/print", headers=who, json={"printer_id": zebra["id"], "lot_ids": [lot["id"]], **over})  # noqa: E731
    assert send(login(SUP_RB)).status_code == 403                       # a lot at another site
    assert send(login(STEWARD)).status_code == 403
    assert send(sup, copies=50, lot_ids=[lot["id"]] * 5).status_code == 400   # 250 labels at once
    assert client.post(f"{PRINTERS}/print", headers=sup, json={"printer_id": 999, "lot_ids": [lot["id"]]}).status_code == 404
    client.put(f"{PRINTERS}/{zebra['id']}", headers=m, json={"name": "Zebra A", "host": "192.168.1.50", "port": 1})   # nothing listens on port 1
    down = send(sup)
    assert down.status_code == 502 and "Could not reach the label printer" in down.json()["detail"] and "192.168" not in down.json()["detail"]
    client.put(f"{PRINTERS}/{zebra['id']}", headers=m, json={"name": "Zebra A", "host": "192.168.1.50", "port": printer.port, "active": False})
    assert send(sup).status_code == 404                                  # switched off


def test_the_sample_label_as_zpl_is_for_managers_testing_a_usb_zebra(client, login):
    zpl = client.get(f"{PRINTERS}/test-zpl", headers=login(MGR))
    assert zpl.status_code == 200 and zpl.text.startswith("^XA") and "TEST-0001" in zpl.text
    assert client.get(f"{PRINTERS}/test-zpl", headers=login(SUP)).status_code == 403


def test_the_sample_label_as_a_75_by_50_pdf_for_the_browsers_print_dialog(client, login):
    pdf = client.get(f"{PRINTERS}/test-pdf", headers=login(MGR))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and pdf.headers["content-type"] == "application/pdf"
    assert client.get(f"{PRINTERS}/test-pdf", headers=login(SUP)).status_code == 403


def test_labels_can_be_turned_180_degrees_for_a_printer_that_feeds_them_upside_down(client, login, db, clock, printer):
    m = login(MGR)
    normal = client.get(f"{PRINTERS}/test-zpl", headers=m).text
    flipped = client.get(f"{PRINTERS}/test-zpl?flip=true", headers=m).text
    assert "^POI" not in normal and "^POI" in flipped
    assert b"/Rotate 180" in client.get(f"{PRINTERS}/test-pdf?flip=true", headers=m).content
    assert b"/Rotate 180" not in client.get(f"{PRINTERS}/test-pdf", headers=m).content


def test_the_label_as_a_page_asks_the_browser_for_75_by_50_mm_with_no_margins(client, login, db, clock):
    m = login(MGR)
    page = client.get(f"{PRINTERS}/test-html", headers=m)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "size: 75mm 50mm; margin: 0" in page.text and "TEST-0001" in page.text and "<svg" in page.text and "window.print()" in page.text
    assert "USE BY 06 Jan 2026 09:00" in page.text and 'class="label flip"' not in page.text
    assert 'class="label flip"' in client.get(f"{PRINTERS}/test-html?flip=true", headers=m).text
    assert client.get(f"{PRINTERS}/test-html", headers=login(SUP)).status_code == 403
    lot = receive(client, login(SUP), db, food(client, m)).json()
    mine = client.get(f"/api/lots/labels?ids={lot['id']}&fmt=html", headers=login(SUP))
    assert mine.status_code == 200 and lot["code"] in mine.text


def test_the_browser_label_can_be_made_for_portrait_50_by_75_stock(client, login):
    m = login(MGR)
    tall = client.get(f"{PRINTERS}/test-html?layout=portrait", headers=m).text
    assert "size: 50mm 75mm; margin: 0" in tall and "TEST-0001" in tall and "PACK 3 OF 24" in tall and "Origin: Australia" in tall
    assert "size: 75mm 50mm" not in tall
    assert "size: 75mm 50mm; margin: 0" in client.get(f"{PRINTERS}/test-html", headers=m).text
    assert 'class="label flip"' in client.get(f"{PRINTERS}/test-html?layout=portrait&flip=true", headers=m).text


def test_the_qr_opens_the_lot_in_the_app_through_the_site_address(client, login, db, clock, monkeypatch):
    from app.config import settings
    m = login(MGR)
    lot = receive(client, login(SUP), db, food(client, m)).json()
    plain = client.get(f"/api/lots/labels?ids={lot['id']}&fmt=zpl", headers=m).text
    assert f"^FDMA,{lot['code']}^FS" in plain                                    # no site address known: the plain code, as before
    page = {**m, "Referer": "https://plato.example.com/traceability?tab=lots"}
    linked = client.get(f"/api/lots/labels?ids={lot['id']}&fmt=zpl", headers=page).text
    assert f"^FDMA,https://plato.example.com/l/{lot['code']}^FS" in linked
    monkeypatch.setattr(settings, "public_url", "https://labels.example.org/")
    configured = client.get(f"/api/lots/labels?ids={lot['id']}&fmt=zpl", headers=page).text
    assert f"^FDMA,https://labels.example.org/l/{lot['code']}^FS" in configured   # the configured address wins over the page
    assert client.get(f"{PRINTERS}/test-zpl", headers=m).text.count("https://labels.example.org/l/TEST-0001") == 1
    monkeypatch.setattr(settings, "public_url", "")
    assert "javascript" not in client.get(f"/api/lots/labels?ids={lot['id']}&fmt=zpl", headers={**m, "Referer": "javascript:alert(1)"}).text


def test_a_manual_label_has_no_lot_and_no_qr_and_prints_at_the_same_size(client, login, db, clock, printer):
    m, sup = login(MGR), login(SUP)
    q = "item=Staff%20meal%20chicken&detail=Rice%20and%20chicken&storage=Keep%20chilled&use_by=2030-01-02T10:00:00Z&made_at=2030-01-01T10:00:00Z&copies=2"
    zpl = client.get(f"/api/lots/custom-labels?{q}&fmt=zpl", headers=sup)
    assert zpl.status_code == 200
    assert zpl.text.count("^XA") == 2 and "^BQN" not in zpl.text and "Staff meal chicken" in zpl.text and "USE BY 02 Jan 2030" in zpl.text and "MANUAL LABEL" in zpl.text and "KEEP CHILLED" in zpl.text and "^PW599" in zpl.text
    assert client.get(f"/api/lots/custom-labels?{q}", headers=sup).content.startswith(b"%PDF")
    for layout in ("landscape", "portrait"):
        page = client.get(f"/api/lots/custom-labels?{q}&fmt=html&layout={layout}", headers=sup).text
        assert "<svg" not in page and "Staff meal chicken" in page and "USE BY" in page
    none = client.get("/api/lots/custom-labels?item=Sauce%20pot&fmt=html", headers=sup).text
    assert 'class="band"' not in none                                          # no use-by typed: no band is printed
    assert client.get("/api/lots/custom-labels?item=Sauce&made_at=2030-01-02T10:00:00Z&use_by=2030-01-01T10:00:00Z", headers=sup).status_code == 400
    zebra = add(client, m, host="192.168.1.50", name="Pass Zebra").json()
    client.put(f"{PRINTERS}/{zebra['id']}", headers=m, json={"name": "Pass Zebra", "host": "192.168.1.50", "port": printer.port, "dpi": 203})
    sent = client.post(f"{PRINTERS}/print", headers=sup, json={"printer_id": zebra["id"], "custom": {"item": "Staff meal chicken", "copies": 3}})
    assert sent.status_code == 200 and sent.json()["printed"] == 3 and printer.text.count("^XA") == 3
    assert client.post(f"{PRINTERS}/print", headers=sup, json={"printer_id": zebra["id"]}).status_code == 400


def test_the_manual_label_gets_its_use_by_from_the_shelf_life_rule(client, login, db, clock):
    m, sup = login(MGR), login(SUP)
    q = "food_group=mince&condition=frozen&made_at=2030-01-01T10:00:00Z"
    none = client.get(f"/api/lots/shelf-life-preview?{q}", headers=sup).json()
    assert none["use_by"] is None and "No shelf-life rule" in none["problem"]
    assert client.put("/api/lots/rules", headers=m, json={"food_group": "mince", "condition": "frozen", "hours": 720}).status_code == 200
    assert client.put("/api/lots/rules", headers=m, json={"food_group": "mince", "condition": "chilled_raw", "hours": 24}).status_code == 200
    assert client.get(f"/api/lots/shelf-life-preview?{q}", headers=sup).json() == {"use_by": "2030-01-31T10:00:00Z", "problem": None, "vacuum_rule": False}
    assert client.get("/api/lots/shelf-life-preview?food_group=mince&condition=chilled_raw&made_at=2030-01-01T10:00:00Z", headers=sup).json()["use_by"] == "2030-01-02T10:00:00Z"
    assert client.get("/api/lots/shelf-life-preview?food_group=nonsense&condition=frozen", headers=sup).status_code == 422


def test_a_manager_can_lock_the_manual_label_for_butchers(client, login, db, clock, printer):
    from .test_traceability import butcher
    m, sup = login(MGR), login(SUP)
    c = butcher(client, db, m)
    q = "item=Staff%20meal&use_by=2030-01-02T10:00:00Z&made_at=2030-01-01T10:00:00Z"
    on = lambda v: client.put("/api/settings", json={"values": {"lots.lock_manual_label_for_butchers": v}}, headers=m)
    assert client.get("/api/lots/manual-label-access", headers=c).json() == {"locked": False}
    assert client.get(f"/api/lots/custom-labels?{q}", headers=c).status_code == 200
    assert on(1).status_code == 200
    assert client.get("/api/lots/manual-label-access", headers=c).json() == {"locked": True}
    locked = client.get(f"/api/lots/custom-labels?{q}", headers=c)
    assert locked.status_code == 403 and "locked" in locked.json()["detail"]
    assert client.get("/api/lots/shelf-life-preview?food_group=mince&condition=frozen", headers=c).status_code == 403
    zebra = add(client, m, host="192.168.1.50", name="Pass Zebra").json()
    client.put(f"{PRINTERS}/{zebra['id']}", headers=m, json={"name": "Pass Zebra", "host": "192.168.1.50", "port": printer.port, "dpi": 203})
    assert client.post(f"{PRINTERS}/print", headers=c, json={"printer_id": zebra["id"], "custom": {"item": "Staff meal"}}).status_code == 403
    assert client.get(f"/api/lots/custom-labels?{q}", headers=sup).status_code == 200            # a receiver who does not portion is not a butcher
    assert client.get(f"/api/lots/custom-labels?{q}", headers=m).status_code == 200
    assert client.get("/api/lots/manual-label-access", headers=m).json() == {"locked": False}
    assert on(0).status_code == 200
    assert client.get(f"/api/lots/custom-labels?{q}", headers=c).status_code == 200


def test_the_manual_label_uses_the_vacuum_rule_and_warns_not_to_refreeze_chilled_food(client, login, db, clock):
    m, sup = login(MGR), login(SUP)
    put = lambda cond, hours: client.put("/api/lots/rules", headers=m, json={"food_group": "mince", "condition": cond, "hours": hours})
    for cond, hours in (("chilled_raw", 24), ("frozen", 720)):
        assert put(cond, hours).status_code == 200
    base = "food_group=mince&vacuum_packed=true&made_at=2030-01-01T10:00:00Z"
    plain = client.get(f"/api/lots/shelf-life-preview?{base}&condition=vacuum_chilled", headers=sup).json()
    assert plain == {"use_by": "2030-01-02T10:00:00Z", "problem": None, "vacuum_rule": False}  # no vacuum rule yet: the chilled one, and it says so
    assert put("vacuum_chilled", 72).status_code == 200 and put("frozen_vacuum", 1440).status_code == 200
    assert client.get(f"/api/lots/shelf-life-preview?{base}&condition=vacuum_chilled", headers=sup).json() == {"use_by": "2030-01-04T10:00:00Z", "problem": None, "vacuum_rule": True}
    assert client.get(f"/api/lots/shelf-life-preview?{base}&condition=frozen", headers=sup).json()["use_by"] == "2030-03-02T10:00:00Z"
    html = lambda extra: client.get(f"/api/lots/custom-labels?item=Burger&fmt=html{extra}", headers=sup).text
    assert "DO NOT REFREEZE" in html("&chilled=true")
    assert "DO NOT REFREEZE" not in html("")


def test_a_frozen_lot_label_has_a_blank_date_gun_area_and_no_thick_use_by_box(client, login, db, clock):
    from app.services import labels
    from .test_traceability import butcher, food, receive, rule
    m, sup = login(MGR), login(SUP)
    item = food(client, m)
    rule(client, m)
    frozen = receive(client, sup, db, item, condition="frozen", temp_c=-19, qty=4, unit="kg", expiry_on="2026-12-30").json()
    chilled = receive(client, sup, db, item, supplier_lot="CH1", condition="chilled_raw", temp_c=3, qty=4, unit="kg", expiry_on="2026-03-10").json()
    page = lambda lot, fmt: client.get(f"/api/lots/labels?ids={lot['id']}&fmt={fmt}", headers=sup)
    html, zpl = page(frozen, "html").text, page(frozen, "zpl").text
    assert 'class="datebox"' in html and "AFTER DEFROSTING" in html and "boxed" in html
    assert "AFTER DEFROSTING" in zpl and "USE BY" in zpl and f"^GB{round(69 * 203 / 25.4)}," not in zpl          # dotted dashes, not one full-width box
    assert page(frozen, "pdf").content.startswith(b"%PDF")
    plain = page(chilled, "html").text
    assert "datebox" not in plain.split("</style>")[1] and "AFTER DEFROSTING" not in plain                      # only frozen labels carry it
    assert "AFTER DEFROSTING" not in page(chilled, "zpl").text
    info = {"code": "X-1", "item": "Beef", "condition": "Frozen", "pack": "Pack 1 of 2", "use_by": "1 Jan 2030 10:00", "link": "https://x/l/X-1", "date_box": True}
    assert labels.labels_pdf([info]).startswith(b"%PDF") and "portrait" not in labels.labels_html([info])
    portrait = labels.labels_html([{**info, "warning": "Refrozen"}], layout="portrait")                         # the tall label has the sticker area and the refrozen flag too
    assert "AFTER DEFROSTING" in portrait and "REFROZEN" in portrait and 'class="datebox"' in portrait
    assert "AFTER DEFROSTING" not in labels.labels_html([{**info, "date_box": False}], layout="portrait")      # other conditions keep the plain portrait label


def test_long_supplier_and_date_lines_on_the_portrait_label_are_made_to_fit_not_cut_off():
    from app.services import labels
    info = {"code": "2026102-1-1", "item": "Veal", "condition": "Frozen", "use_by": "21 Jan 2027 11:42", "link": "https://x/l/X", "date_box": True, "supplier": "Fresh Express International Foods Trading LLC",
            "produced": "03 Mar 2026", "expiry": "21 Feb 2027", "expiry_limits": True, "stamped": "22 Dec 2026", "stamp_label": "Portioned", "by": "AA"}
    lines = [text for text, _ in labels._portrait_facts(info)]
    assert lines == ["Supplier: Fresh Express International", "Foods Trading LLC", "Portioned 22 Dec 2026 by AA"] or (len(lines) <= 4 and lines[0].startswith("Supplier: Fresh Express"))    # the supplier name only: no batch, no produced or expiry dates
    assert not any(word in " ".join(lines) for word in ("Prod", "Expiry", "Exp ", "limits", "lot "))
    assert labels._portrait_facts({**info, "supplier_lot": "01181126"}) == labels._portrait_facts(info)                  # the supplier's batch stays off the label (it is behind the QR code)


def test_labels_without_a_qr_code_have_none_in_html_pdf_or_zpl_and_a_larger_lot_code():
    from app.services import labels
    info = {"code": "2026103-2", "item": "Beef Striploin", "condition": "Chilled, raw", "use_by": "25 Dec 2026 17:30", "link": "https://x/l/X", "origin": "Ireland", "supplier": "Fresh Express",
            "stamp_label": "Portioned", "stamped": "22 Dec 2026", "by": "AA"}
    frozen = {**info, "condition": "Frozen", "date_box": True, "warning": "Refrozen", "use_by": "21 Jan 2027"}
    for sample in (info, frozen):
        with_qr, without = {**sample}, {**sample, "qr": False}
        for layout in ("landscape", "portrait"):
            assert 'class="qr"' in labels.labels_html([with_qr], layout=layout) and 'class="qr"' not in labels.labels_html([without], layout=layout)
            assert 'noqr"' in labels.labels_html([without], layout=layout) and 'noqr"' not in labels.labels_html([with_qr], layout=layout)
        assert "^BQN" in labels.labels_zpl([with_qr]) and "^BQN" not in labels.labels_zpl([without])
        assert labels.labels_pdf([without]).startswith(b"%PDF") and len(labels.labels_pdf([without])) != len(labels.labels_pdf([with_qr]))
    assert "Chilled, raw" in labels.labels_zpl([{**info, "qr": False}])                                   # the condition is still printed, as its own line
    assert "^BQN" not in labels.labels_zpl([{**info, "custom": True}])                                        # a manual label never had one
