"""The price folder: approval, editing, CSV, shared words, the try box."""

import pytest

from conftest import clinic_id, price_id
from dentdesk.clinic import prices
from dentdesk.patient import words

pytest_plugins = ["test_clinic_support"]


def row(db, code, slug="demo-tirana"):
    return db.execute(
        "SELECT * FROM prices WHERE code = ? AND clinic_id = ?", (code, clinic_id(db, slug))
    ).fetchone()


def csv_bytes(*lines, header=None):
    head = header or "code,unit,price_eur,name_it,name_fr,name_en,words_it,words_fr,words_en"
    return ("\r\n".join([head, *lines]) + "\r\n").encode("utf-8")


def upload(client, data, name="p.csv"):
    return client.post("/prices/import", files={"file": (name, data, "text/csv")})


def test_page_lists_entries_and_explains(sign_in):
    answer = sign_in("desk.tirana").get("/prices")
    assert answer.status_code == 200
    assert "Titanium implant" in answer.text
    assert "Answers patients" in answer.text
    assert "How it works" in answer.text


def test_desk_cannot_approve_but_dentist_can(db, sign_in):
    entry = row(db, "veneer")
    with db:
        db.execute("UPDATE prices SET name_en = 'Veneer x' WHERE id = ?", (entry["id"],))
    entry = row(db, "veneer")
    assert entry["approved_by"] is None
    revision = entry["revision"]
    desk = sign_in("desk.tirana")
    assert (
        desk.post(f"/prices/{entry['id']}/approve", data={"revision": revision}).status_code == 403
    )
    assert row(db, "veneer")["approved_by"] is None
    dentist = sign_in("dentist.tirana")
    answer = dentist.post(f"/prices/{entry['id']}/approve", data={"revision": revision})
    assert answer.status_code == 303
    assert answer.headers["location"] == "/prices?done=approved"
    assert row(db, "veneer")["approved_by"] is not None
    assert (
        db.execute("SELECT COUNT(*) FROM activity WHERE action = 'approve_price'").fetchone()[0]
        == 1
    )


def test_stale_approval_is_refused(db, sign_in):
    entry = row(db, "veneer")
    with db:
        db.execute("UPDATE prices SET price_cents = 26000 WHERE id = ?", (entry["id"],))
    seen = row(db, "veneer")["revision"]
    with db:
        db.execute("UPDATE prices SET price_cents = 9900 WHERE id = ?", (entry["id"],))
    answer = sign_in("dentist.tirana").post(
        f"/prices/{entry['id']}/approve", data={"revision": seen}
    )
    assert answer.status_code == 409
    assert "changed or archived" in answer.text
    assert row(db, "veneer")["approved_by"] is None


def test_approve_all_is_all_or_nothing(db, sign_in):
    with db:
        db.execute("UPDATE prices SET name_en = 'A1' WHERE code = 'veneer'")
        db.execute("UPDATE prices SET name_en = 'A2' WHERE code = 'whitening'")
    a, b = row(db, "veneer"), row(db, "whitening")
    dentist = sign_in("dentist.tirana")
    page = dentist.get("/prices").text
    assert "Approve all waiting (2)" in page
    assert "A1" in page and "A2" in page
    with db:
        db.execute("UPDATE prices SET price_cents = 1 + price_cents WHERE id = ?", (b["id"],))
    stale = [f"{a['id']}:{a['revision']}", f"{b['id']}:{b['revision']}"]
    assert dentist.post("/prices/approve-all", data={"seen": stale}).status_code == 409
    assert row(db, "veneer")["approved_by"] is None
    fresh = [f"{a['id']}:{a['revision']}", f"{b['id']}:{row(db, 'whitening')['revision']}"]
    assert dentist.post("/prices/approve-all", data={"seen": fresh}).status_code == 303
    assert row(db, "veneer")["approved_by"] is not None
    assert row(db, "whitening")["approved_by"] is not None
    assert (
        sign_in("desk.tirana").post("/prices/approve-all", data={"seen": fresh}).status_code == 403
    )


FORM = {
    "code": "scaling",
    "unit": "visit",
    "price": "60,50",
    "name_it": "Pulizia",
    "name_fr": "Détartrage",
    "name_en": "Cleaning",
    "words_it": "pulizia, igiene",
    "words_fr": "détartrage",
    "words_en": "cleaning",
}


def test_add_and_edit_drops_approval(db, sign_in):
    desk = sign_in("desk.tirana")
    assert desk.post("/prices/new", data=FORM).status_code == 303
    new = row(db, "scaling")
    assert new["price_cents"] == 6050 and new["approved_by"] is None
    sign_in("dentist.tirana").post(
        f"/prices/{new['id']}/approve", data={"revision": new["revision"]}
    )
    assert row(db, "scaling")["approved_by"] is not None
    # saving without a change keeps the approval
    assert desk.post(f"/prices/{new['id']}/edit", data=FORM).status_code == 303
    assert row(db, "scaling")["approved_by"] is not None
    assert (
        desk.post(
            f"/prices/{new['id']}/edit", data=FORM | {"words_en": "cleaning, scale"}
        ).status_code
        == 303
    )
    after = row(db, "scaling")
    assert after["approved_by"] is None and after["revision"] == new["revision"] + 1
    assert (
        db.execute("SELECT COUNT(*) FROM activity WHERE action = 'change_price'").fetchone()[0] == 2
    )


@pytest.mark.parametrize(
    ("change", "text"),
    [
        ({"price": "0"}, "above 0"),
        ({"price": "abc"}, "above 0"),
        ({"name_fr": " "}, "French is missing"),
        ({"unit": "box"}, "unit"),
        ({"code": "a b"}, "code"),
        ({"words_it": "", "words_fr": "", "words_en": ""}, "at least one word"),
    ],
)
def test_form_checks(db, sign_in, change, text):
    answer = sign_in("desk.tirana").post("/prices/new", data=FORM | change)
    assert answer.status_code == 400
    assert text in answer.text
    assert row(db, "scaling") is None


def test_duplicate_code_is_refused_and_typing_is_kept(db, sign_in):
    answer = sign_in("desk.tirana").post(
        "/prices/new", data=FORM | {"code": "implant", "name_en": "Typed"}
    )
    assert answer.status_code == 409
    assert "already an entry" in answer.text
    assert 'value="Typed"' in answer.text


def test_html_is_escaped(db, sign_in):
    desk = sign_in("desk.tirana")
    desk.post("/prices/new", data=FORM | {"name_en": "<script>alert(1)</script>"})
    page = desk.get("/prices").text
    assert "<script>alert(1)" not in page
    assert "&lt;script&gt;" in page


def test_archive_and_restore(db, sign_in):
    entry = row(db, "veneer")
    desk = sign_in("desk.tirana")
    desk.post(f"/prices/{entry['id']}/archive")
    assert row(db, "veneer")["archived"] == 1
    assert "Faccetta" not in desk.get("/prices").text.split("Archived entries")[0]
    desk.post(f"/prices/{entry['id']}/restore")
    back = row(db, "veneer")
    assert back["archived"] == 0 and back["approved_by"] is None


def test_other_clinic_gets_404_on_every_price_route(db, sign_in):
    entry = row(db, "veneer")
    other = sign_in("dentist.durres")
    base = f"/prices/{entry['id']}"
    assert other.get(f"{base}/edit").status_code == 404
    for path in ("/edit", "/archive", "/restore"):
        assert other.post(base + path, data=FORM).status_code == 404
    assert other.post(f"{base}/approve", data={"revision": entry["revision"]}).status_code == 404
    assert row(db, "veneer")["archived"] == 0
    assert row(db, "veneer", "demo-durres")["code"] == "veneer"


def test_shared_word_warning(db, sign_in):
    with db:
        db.execute("UPDATE prices SET words_en = 'Crown, implants' WHERE code = 'veneer'")
        db.execute("UPDATE prices SET words_en = 'implants' WHERE code = 'implant'")
    page = sign_in("desk.tirana").get("/prices").text
    assert "Words that belong to two entries" in page
    assert "implants" in page


def test_no_warning_when_words_are_apart(sign_in):
    assert "belong to two entries" not in sign_in("desk.tirana").get("/prices").text


# ---- CSV -----------------------------------------------------------------------------------


def test_download_has_header_and_bom(sign_in):
    answer = sign_in("desk.tirana").get("/prices.csv")
    assert answer.headers["content-type"].startswith("text/csv")
    assert answer.content.startswith(b"\xef\xbb\xbfcode,unit,price_eur,")
    assert b"implant,tooth,450," in answer.content


def test_round_trip_changes_nothing(db, sign_in):
    desk = sign_in("desk.tirana")
    before = [dict(r) for r in db.execute("SELECT * FROM prices ORDER BY id")]
    data = desk.get("/prices.csv").content
    answer = upload(desk, data)
    assert answer.status_code == 303
    assert "added=0&changed=0&same=6" in answer.headers["location"]
    assert [dict(r) for r in db.execute("SELECT * FROM prices ORDER BY id")] == before


def test_upload_adds_updates_and_keeps_others(db, sign_in):
    desk = sign_in("desk.tirana")
    data = csv_bytes(
        "implant;tooth;480;Impianto;Implant;Implant;impianto;implant;implant",
        "new-one,item,12.5,Uno,Un,One,uno,un,one",
    ).replace(b",", b";")
    # semicolon file: words stay without commas here
    answer = upload(desk, data.replace(b"code;unit", b"code;unit"))
    assert answer.status_code == 303, answer.text
    assert "added=1&changed=1&same=0" in answer.headers["location"]
    assert row(db, "implant")["price_cents"] == 48000
    assert row(db, "implant")["approved_by"] is None
    assert row(db, "new-one")["price_cents"] == 1250
    assert row(db, "veneer")["approved_by"] is not None  # not in the file: stays


def test_upload_with_bom_and_commas_in_quoted_words(db, sign_in):
    data = b"\xef\xbb\xbf" + csv_bytes('x1,tooth,10,A,B,C,"uno, due","un, deux","one, two"')
    assert upload(sign_in("desk.tirana"), data).status_code == 303
    assert row(db, "x1")["words_it"] == "uno, due"


def test_bad_file_saves_nothing_and_lists_every_problem(db, sign_in):
    data = csv_bytes(
        "good,tooth,10,A,B,C,a,b,c",
        "bad1,tooth,-5,A,B,C,a,b,c",
        "bad2,box,10,A,,C,a,b,c",
        "good,tooth,10,A,B,C,a,b,c",
        "short,tooth",
    )
    answer = upload(sign_in("desk.tirana"), data)
    assert answer.status_code == 400
    for expected in (
        "Row 3:",
        "Row 4:",
        "French is missing",
        "Row 5:",
        "already in row 2",
        "Row 6:",
    ):
        assert expected in answer.text
    assert row(db, "good") is None and row(db, "bad1") is None


@pytest.mark.parametrize(
    ("data", "text"),
    [
        (b"", "empty"),
        (b"\xff\xfe\x00bad", "UTF-8"),
        (b"code,unit\r\nx,tooth\r\n", "missing columns"),
        (
            csv_bytes(
                "a,tooth,1,A,B,C,a,b,c",
                header="code,unit,price_eur,name_it,name_fr,name_en,words_it,words_fr,words_en,extra",
            ),
            "unknown columns",
        ),
        (b"x" * (200 * 1024 + 1), "larger than 200 KB"),
        (csv_bytes(*[f"c{i},tooth,1,A,B,C,a,b,c" for i in range(501)]), "more than 500 rows"),
    ],
)
def test_bad_files(db, sign_in, data, text):
    answer = upload(sign_in("desk.tirana"), data)
    assert answer.status_code == 400
    assert text in answer.text
    assert db.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 12


def test_500_rows_are_accepted(db, sign_in):
    data = csv_bytes(*[f"c{i},tooth,1,A,B,C,a{i},b{i},c{i}" for i in range(500)])
    assert upload(sign_in("desk.tirana"), data).status_code == 303
    assert db.execute("SELECT COUNT(*) FROM prices").fetchone()[0] == 12 + 500


def test_formulas_are_neutralised_and_round_trip(db):
    with db:
        db.execute(
            "UPDATE prices SET name_en = '=SUM(A1)', words_en = '@x, +y' WHERE code = 'veneer'"
        )
    data = prices.export_csv(prices.entries(db, clinic_id(db)))
    text = data.decode("utf-8-sig")
    assert "'=SUM(A1)" in text and "'@x, +y" in text
    rows, problems = prices.parse_csv(data)
    assert not problems
    veneer = next(entry for _, entry in rows if entry.code == "veneer")
    assert veneer.names["en"] == "=SUM(A1)"
    assert veneer.words["en"] == "@x, +y"


def test_other_clinic_import_does_not_touch_this_one(db, sign_in):
    data = csv_bytes("implant,tooth,1,A,B,C,a,b,c")
    upload(sign_in("desk.durres"), data)
    assert row(db, "implant")["price_cents"] == 45000
    assert row(db, "implant", "demo-durres")["price_cents"] == 100


# ---- try a sentence ------------------------------------------------------------------------


def test_try_box_uses_the_matcher(db, sign_in, monkeypatch):
    seen = {}

    def fake(entries, text):
        seen["names"] = {entry["code"] for entry in entries}
        seen["text"] = text
        return words.Found([words.Match(price_id(db, "implant"), 2, "impianti")], False)

    monkeypatch.setattr(words, "find", fake)
    answer = sign_in("desk.tirana").post("/prices/try", data={"text": "voglio 2 impianti <b>"})
    assert answer.status_code == 200
    assert "Titanium implant" in answer.text and "impianti" in answer.text
    assert "Number: 2" in answer.text
    assert "&lt;b&gt;" in answer.text
    assert "implant" in seen["names"] and "veneer" in seen["names"]


def test_try_box_with_the_real_matcher(sign_in):
    desk = sign_in("desk.tirana")
    answer = desk.post("/prices/try", data={"text": "Quanto costano 3 impianti?"})
    assert "Titanium implant" in answer.text and "Number: 3" in answer.text
    assert "Nothing matches" in desk.post("/prices/try", data={"text": "ciao"}).text


def test_try_box_says_when_two_entries_share_the_word(db, sign_in):
    with db:
        db.execute("UPDATE prices SET words_it = words_it || ', impianti' WHERE code = 'veneer'")
    answer = sign_in("desk.tirana").post("/prices/try", data={"text": "Quanto costano 3 impianti?"})
    assert "belong to two entries" in answer.text
    assert "Nothing matches" not in answer.text and "Number: 3" not in answer.text
