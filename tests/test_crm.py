import io
from datetime import date, datetime

import openpyxl
import pytest

from crm import next_month
from database import db


def _sheet(*rows):
    book, buffer = openpyxl.Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(buffer)
    buffer.seek(0)
    return {"file": (buffer, "leads.xlsx")}


def test_leads_can_be_added_changed_and_deleted_by_their_owner_only(business):
    a, b = business(), business()
    lead = a.api.post("/admin/leads", json={"business": "Balaji Pumps", "phone": "93478 99969"}, headers=a.admin).get_json()["lead"]
    assert lead["stage"] == "Not contacted"
    url = f"/admin/leads/{lead['leadId']}"
    assert b.api.get("/admin/leads", headers=b.admin).get_json()["leads"] == []
    assert b.api.patch(url, json={"stage": "Won"}, headers=b.admin).status_code == 404
    assert b.api.delete(url, headers=b.admin).status_code == 404
    changed = a.api.patch(url, json={"stage": "Interested", "nextDate": "2027-01-05"}, headers=a.admin).get_json()["lead"]
    assert (changed["stage"], changed["nextDate"], changed["business"]) == ("Interested", "2027-01-05", "Balaji Pumps")
    assert a.api.patch(url, json={"stage": "Maybe"}, headers=a.admin).status_code == 400
    assert a.api.delete(url, headers=a.admin).status_code == 200


def test_lead_sheet_is_imported_once(business):
    shop = business()
    rows = [("Priority", "Business", "Phone", "Agreed to WhatsApp?", "Status", "Next date", "Notes", "Reviews"),
            ("A", "Balaji Pumps", "+91 93478 99969", "Yes", "Spoke once", datetime(2027, 1, 5), None, 871),
            ("B", "City Clinic", None, "Not asked", "Something else", None, "Call after 5", 3), (None,) * 8]
    post = lambda data: shop.api.post("/admin/leads/import", data=data, headers=shop.admin)
    assert post(_sheet(*rows)).get_json() == {"added": 2}
    assert post(_sheet(*rows)).get_json() == {"added": 0}
    one, two = shop.api.get("/admin/leads", headers=shop.admin).get_json()["leads"]
    assert (one["business"], two["business"]) == ("Balaji Pumps", "City Clinic")
    assert (one["stage"], one["agreed"], one["nextDate"]) == ("Spoke once", True, "2027-01-05")
    assert (two["stage"], two["agreed"], two["notes"], two["phone"]) == ("Not contacted", False, "Call after 5", "")
    assert post(_sheet(("Name",), ("x",))).status_code == 422
    assert post({"file": (io.BytesIO(b"not a sheet"), "x.xlsx")}).status_code == 422


def test_a_payment_ends_the_trial_and_moves_the_due_date(business):
    shop = business(trialDays=3)
    base = f"/admin/project/{shop.project_id}"
    pay = lambda **v: shop.api.post(f"{base}/payments", json={"amount": 1999, "aiMode": "standard", **v}, headers=shop.admin)
    assert pay(paidOn="2027-01-31").get_json()["nextPaymentDue"] == "2027-02-28"
    assert db["adminprojects"].find_one({"projectId": shop.project_id})["trialEndsAt"] is None
    second = pay(paidOn="2027-02-20").get_json()  # early: no days are lost
    assert second["nextPaymentDue"] == "2027-03-28"
    assert shop.api.delete(f"{base}/payments/{second['paymentId']}", headers=shop.admin).status_code == 200
    account = shop.api.get(f"{base}/account", headers=shop.admin).get_json()
    assert account["account"]["nextPaymentDue"] == "2027-02-28" and len(account["payments"]) == 1
    for bad in (0, -5, "100", True, 10.5):
        assert pay(amount=bad).status_code == 400


def test_account_routes_refuse_another_admin(business):
    a, b = business(), business()
    base = f"/admin/project/{a.project_id}"
    for method, path in (("GET", "/account"), ("PATCH", "/account"), ("POST", "/payments"), ("DELETE", "/payments/x"),
                         ("POST", "/logins"), ("DELETE", "/logins/919800000000")):
        assert a.api.open(base + path, method=method, json={}, headers=b.admin).status_code == 404, path
        assert a.api.open(base + path, method=method, json={}).status_code == 401, path


@pytest.mark.parametrize("day,expected", [(date(2026, 12, 27), date(2027, 1, 27)), (date(2027, 1, 31), date(2027, 2, 28)),
                                          (date(2028, 1, 30), date(2028, 2, 29))])
def test_next_month(day, expected):
    assert next_month(day) == expected
