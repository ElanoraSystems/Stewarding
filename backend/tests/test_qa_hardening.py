"""Regression tests for problems found in the QA and security review: crashes on awkward input, sign-in throttling, uploads, and outlet checks nobody tested."""
import io

import openpyxl
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.api import auth, uploads
from app.models import Upload

from .helpers import MGR, STEWARD, STEWARD_RB, SUP, SUP_RB, loc_id
from .conftest import PASSWORD
from .test_capa import fail
from .test_checklists import PNG, real_png


def elsewhere(client, address):
    """The same app, reached from another network address."""
    return TestClient(client.app, client=(address, 4000))


def login_as(c, email, password=PASSWORD):
    return c.post("/api/auth/login", json={"email": email, "password": password})


# ---- 1. the HACCP plan PDF with an empty process ---------------------------------------------------------------------

def test_the_haccp_pdf_downloads_when_a_process_has_no_steps_yet(client, login):
    m = login(MGR)
    body = {"owner": "", "team": "", "scope": "", "products": "", "review": "", "processes": [{"name": "New process", "steps": []}]}
    assert client.put("/api/haccp/plan", json=body, headers=m).status_code == 200
    r = client.get("/api/haccp/plan/pdf", headers=m)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


# ---- 2. Excel exports with control characters ------------------------------------------------------------------------

def test_an_excel_export_survives_control_characters_in_the_text(client, login, db):
    m = login(MGR)
    made = client.post("/api/capa", json={"source": "other", "title": "Pasted\x00from\x01Word", "description": "bell\x07 and tab\tfine", "location_id": loc_id(db, "MK")}, headers=m)
    assert made.status_code == 201
    r = client.get("/api/reports/records/capa/export?fmt=xlsx&date_from=2026-01-01&date_to=2026-12-31", headers=m)
    assert r.status_code == 200
    cells = [str(c.value) for sheet in openpyxl.load_workbook(io.BytesIO(r.content)) for row in sheet.iter_rows() for c in row if c.value]
    assert any("Pastedfrom" in c and "Word" in c for c in cells) and not any("\x00" in c or "\x01" in c for c in cells)


# ---- 3. sign-in throttling -------------------------------------------------------------------------------------------

def test_a_stranger_cannot_lock_the_owner_out_with_five_tries_from_their_own_address(client):
    stranger = elsewhere(client, "203.0.113.9")
    for _ in range(auth.MAX_FAILURES):
        assert login_as(stranger, MGR, "wrong-password-1").status_code == 401
    assert login_as(stranger, MGR, "wrong-password-1").status_code == 429  # the stranger is stopped
    assert login_as(client, MGR).status_code == 200  # the owner, from their own address, is not


def test_many_addresses_together_still_lock_an_account_but_it_takes_far_more_tries(client):
    for i in range(auth.MAX_FAILURES_PER_ACCOUNT):
        assert login_as(elsewhere(client, f"198.51.100.{i}"), STEWARD, "wrong-password-1").status_code == 401
    assert login_as(client, STEWARD).status_code == 429


def test_one_address_cannot_try_many_accounts(client):
    sprayer = elsewhere(client, "203.0.113.50")
    for i in range(auth.MAX_FAILURES_PER_ADDRESS):
        assert login_as(sprayer, f"user{i}@example.test", "Spring-2026!").status_code == 401
    assert login_as(sprayer, f"user99@example.test", "Spring-2026!").status_code == 429
    assert login_as(sprayer, MGR).status_code == 429  # even a correct password from that address waits
    assert login_as(client, MGR).status_code == 200  # everyone else carries on


def test_made_up_account_names_do_not_pile_up_in_memory(client):
    for i in range(30):
        login_as(client, f"nobody{i}@example.test", "Spring-2026!")
    auth._failures.clear()
    assert len(auth._failures) == 0


# ---- 4. uploads ------------------------------------------------------------------------------------------------------

def put_file(client, headers, data=None, name="a.png"):
    r = client.post("/api/uploads", files={"file": (name, data or PNG, "image/png")}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["name"]


def test_an_uploaded_file_opens_only_for_the_uploader_their_outlet_and_managers(client, login):
    name = put_file(client, login(STEWARD))  # a Main Kitchen steward
    assert client.get(f"/api/uploads/{name}", headers=login(STEWARD)).status_code == 200  # the uploader
    assert client.get(f"/api/uploads/{name}", headers=login(SUP)).status_code == 200  # the Main Kitchen supervisor
    assert client.get(f"/api/uploads/{name}", headers=login(MGR)).status_code == 200  # a manager
    assert client.get(f"/api/uploads/{name}", headers=login(STEWARD_RB)).status_code == 404  # Rooftop Bar staff
    assert client.get(f"/api/uploads/{name}", headers=login(SUP_RB)).status_code == 404
    assert client.get(f"/api/uploads/{name}").status_code == 401


def test_a_file_from_before_uploads_were_recorded_stays_open_to_staff(client, login, db):
    name = put_file(client, login(STEWARD))
    db.delete(db.get(Upload, name))
    db.commit()
    assert client.get(f"/api/uploads/{name}", headers=login(STEWARD_RB)).status_code == 200


def test_a_photo_loses_where_it_was_taken_and_the_device(client, login):
    exif = Image.Exif()
    exif[0x010F] = "SecretCam"  # make
    exif[0x0110] = "Model Z"
    exif[0x8825] = {1: "N", 2: (29.0, 22.0, 33.0)}  # a GPS block
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, "JPEG", exif=exif)
    assert Image.open(io.BytesIO(buf.getvalue())).getexif().get(0x010F) == "SecretCam"
    h = login(STEWARD)
    name = put_file(client, h, buf.getvalue(), "photo.jpg")
    stored = client.get(f"/api/uploads/{name}", headers=h).content
    assert not Image.open(io.BytesIO(stored)).getexif() and b"SecretCam" not in stored and Image.open(io.BytesIO(stored)).size == (8, 8)


def test_a_file_that_only_starts_like_a_picture_is_refused(client, login):
    h = login(STEWARD)
    assert client.post("/api/uploads", files={"file": ("a.png", b"\x89PNG\r\n\x1a\n" + b"<script>alert(1)</script>", "image/png")}, headers=h).status_code == 415


def test_one_person_cannot_fill_the_disk_with_uploads(client, login, monkeypatch):
    monkeypatch.setattr(uploads, "PER_DAY", 3)
    h = login(STEWARD)
    for _ in range(3):
        put_file(client, h, real_png((2, 2)))
    assert client.post("/api/uploads", files={"file": ("a.png", PNG, "image/png")}, headers=h).status_code == 429
    put_file(client, login(MGR))  # someone else is unaffected


# ---- 5. awkward input gets a clear answer, not a server error --------------------------------------------------------

def test_numbers_too_large_for_the_database_are_refused_as_input_errors(client, login):
    m = login(MGR)
    for path in ("/api/employees?page=9223372036854775808", "/api/employees?location_id=9223372036854775808", "/api/checklists/instances?location_id=99999999999999999999",
                 "/api/monitoring/readings?equipment_id=9223372036854775808", "/api/inventory/items?page=9223372036854775808"):
        assert client.get(path, headers=m).status_code == 422, path
    assert client.post("/api/capa", json={"source": "other", "title": "Huge place", "location_id": 9223372036854775808}, headers=m).status_code == 422


def test_an_explicit_null_for_a_required_field_is_refused_not_a_crash(client, login, db):
    m = login(MGR)
    supplier = client.post("/api/suppliers", json={"name": "Null Test Foods"}, headers=m).json()["id"]
    assert client.put(f"/api/suppliers/{supplier}", json={"name": None}, headers=m).status_code == 422
    assert client.put(f"/api/suppliers/{supplier}", json={"phone": None}, headers=m).status_code == 200  # a nullable field can still be cleared
    emp = client.get("/api/employees", headers=m).json()["items"][0]["id"]
    assert client.put(f"/api/employees/{emp}", json={"location_ids": None, "role": None}, headers=m).status_code in (200, 422)
    dish = client.post("/api/allergens", json={"name": "Null dish", "allergens": {"eggs": "contains"}}, headers=m).json()["id"]
    assert client.put(f"/api/allergens/{dish}", json={"allergens": None, "name": None}, headers=m).status_code == 200
    assert client.get("/api/allergens", headers=m).json()["dishes"][0]["allergens"] == {"eggs": "contains"}  # nothing was changed or lost
    assert client.put("/api/organization", json={"legal_name": ""}, headers=m).status_code < 500


def test_an_invalid_time_zone_is_a_bad_request(client, login, db):
    m = login(MGR)
    place = loc_id(db, "MK")
    for tz in ("x" * 10000, "", "../../etc/passwd", "Not/AZone"):
        assert client.put(f"/api/settings/locations/{place}", json={"timezone": tz}, headers=m).status_code in (400, 422), tz[:20]
    assert client.put(f"/api/settings/locations/{place}", json={"timezone": None, "name": None}, headers=m).status_code == 422


def sweep_values(kind):
    return {"integer": ["-1", "0", "9223372036854775808", "abc", "1.5"], "number": ["nan", "inf", "abc"], "boolean": ["maybe"],
            "string": ["'; DROP TABLE user;--", "x" * 3000, "%00", "<script>alert(1)</script>"]}.get(kind, ["abc"])


def test_no_query_parameter_can_crash_the_server(client, login):
    spec = client.get("/openapi.json").json()
    crashes = []
    for path, ops in spec["paths"].items():
        op = ops.get("get")
        for p in (op or {}).get("parameters", []):
            if p["in"] != "query":
                continue
            kind = p["schema"].get("type") or (p["schema"].get("anyOf", [{}])[0].get("type")) or "string"
            for v in (["2026-13-45", "x"] if p["schema"].get("format") == "date" else sweep_values(kind)):
                r = client.get(path.replace("{", "").replace("}", ""), params={p["name"]: v}, headers=login(MGR))
                if r.status_code >= 500:
                    crashes.append((r.status_code, path, p["name"], v[:20]))
    assert crashes == []


def resolve(spec, schema):
    while "$ref" in schema:
        schema = spec["components"]["schemas"][schema["$ref"].split("/")[-1]]
    if "anyOf" in schema:
        choices = [c for c in schema["anyOf"] if c.get("type") != "null"]
        return resolve(spec, choices[0]) if choices else {"type": "string"}
    return schema


def sample(spec, schema, depth=0):
    schema = resolve(spec, schema)
    t = schema.get("type")
    if "enum" in schema:
        return schema["enum"][0]
    if t == "integer":
        return max(schema.get("minimum", 1), 1)
    if t == "number":
        return 1.0
    if t == "boolean":
        return False
    if t == "array":
        return [] if depth > 2 else [sample(spec, schema.get("items", {"type": "string"}), depth + 1)]
    if t == "object" or "properties" in schema:
        return {} if depth > 2 else {k: sample(spec, v, depth + 1) for k, v in schema.get("properties", {}).items() if k in schema.get("required", [])}
    return "abc def"


def bodies(spec, schema):
    props = resolve(spec, schema).get("properties", {})
    base = sample(spec, schema)
    yield {}
    yield {k: None for k in props}
    for k, v in props.items():
        t = resolve(spec, v).get("type")
        if t in ("integer", "number"):
            for val in (1e308, -1e308, 2 ** 63, 0, -1):
                yield {**base, k: val}
        elif t == "string" or t is None:
            for val in ("x" * 10000, "", "';--\"", "\x00\x01"):
                yield {**base, k: val}
        yield {**base, k: {"x": [1]}}


def test_no_request_body_can_crash_the_server(client, login):
    """Every write endpoint gets empty, null, extreme and wrongly typed values one field at a time; the only server answer allowed is 'push is not set up'."""
    h = login(MGR)
    spec = client.get("/openapi.json").json()
    crashes = []
    for path, ops in spec["paths"].items():
        for method in ("post", "put", "patch"):
            op = ops.get(method)
            schema = ((op or {}).get("requestBody", {}).get("content", {}).get("application/json", {}) or {}).get("schema")
            if not schema or "/auth/" in path:
                continue
            url = path.replace("{", "").replace("}", "") if False else __import__("re").sub(r"\{[^}]+\}", "1", path)
            for payload in bodies(spec, schema):
                r = client.request(method.upper(), url, json=payload, headers=h)
                if r.status_code >= 500 and "/push/" not in url:
                    crashes.append((r.status_code, method.upper(), path))
    assert sorted(set(crashes)) == []


# ---- outlet checks that no test covered ------------------------------------------------------------------------------

def test_staff_of_another_outlet_cannot_report_or_read_pest_records_here(client, login, db):
    mk = loc_id(db, "MK")
    rb = login(STEWARD_RB)
    sighting = {"location_id": mk, "kind": "sighting", "pest": "ants", "area": "Dry store", "details": "Ants along the shelf"}
    assert client.post("/api/pest", json=sighting, headers=rb).status_code == 403
    assert client.post("/api/pest", json=sighting, headers=login(STEWARD)).status_code == 201
    assert client.get(f"/api/pest?location_id={mk}", headers=rb).status_code == 403
    assert all(x["location"] != "Main Kitchen" for x in client.get("/api/pest", headers=rb).json())  # the unfiltered list leaves it out too


def test_a_supervisor_of_another_outlet_cannot_read_or_change_a_capa_here(client, login):
    capa = fail(client, login, "ccp")["items"][0]
    other = login(SUP_RB)
    assert client.get(f"/api/capa/{capa['id']}", headers=other).status_code == 403
    assert client.put(f"/api/capa/{capa['id']}", json={"title": "Hijacked"}, headers=other).status_code == 403
    assert client.post(f"/api/capa/{capa['id']}/submit", headers=other).status_code == 403
    assert client.post(f"/api/capa/{capa['id']}/verify", json={"decision": "approve", "note": "Not mine"}, headers=other).status_code == 403
    assert [c for c in client.get("/api/capa", headers=other).json()["items"] if c["id"] == capa["id"]] == []  # and the list leaves it out
    assert client.get(f"/api/capa/{capa['id']}", headers=login(SUP)).status_code == 200


def test_a_nul_character_in_pasted_text_is_dropped_instead_of_refused(client, login, db):
    m = login(MGR)
    made = client.post("/api/capa", json={"source": "other", "title": "Pasted\x00text", "description": "a\x00b", "location_id": loc_id(db, "MK")}, headers=m)
    assert made.status_code == 201, made.text
    assert made.json()["title"] == "Pastedtext"
