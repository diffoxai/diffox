"""Who else may open a person's page: the logins an account's owner names (`installations.person_page_viewers`), end to end.

The rules: a person's page is for whoever manages the account and for the person themself; and the
account's owner may name others beside themselves, by their GitHub logins, in the settings. Those may open every person's page
of that account, and nothing else changes for them.
"""
from __future__ import annotations


import pytest

from diffox.service import admin_audit, records, settings_writes
from tests.service.api_console import refused
from tests.service.test_the_api_diary import _get, _timeline, reviewed, world  # noqa: F401 - the fixtures
from tests.service.test_the_api_settings import ME, _actions, _signed_in

pytestmark = pytest.mark.usefixtures("_database_gate")


def _stored(db, installation_id: int):
    return db.execute("SELECT person_page_viewers FROM installations WHERE installation_id = %s", (installation_id,)).fetchone()[0]


# ---- the gate ---------------------------------------------------------------------------------------------------------


def test_a_member_the_owner_named_opens_every_page_and_one_no_longer_named_does_not(reviewed, db):  # noqa: F811
    """The person signed in is a member of `beta` (22), where `someone` made a change."""
    refused(_get(reviewed, "22/diary/people/someone"), 404, "not_found")
    assert _timeline(reviewed, 22, days="30", who="someone").json()["matches"] == 1, "control: the account has a change there"
    # NAMING SOMEBODY ELSE OPENS NOTHING FOR THIS READER, and naming them in another account opens nothing in this one
    records.update_installation_settings(db, 22, person_page_viewers=["mona"])
    records.update_installation_settings(db, 21, person_page_viewers=[ME])
    refused(_get(reviewed, "22/diary/people/someone"), 404, "not_found")
    # NAMED, however the login was typed: the page opens, and the people view says so for every account with a login
    records.update_installation_settings(db, 22, person_page_viewers=["mona", ME.upper()])
    opened = _get(reviewed, "22/diary/people/someone")
    assert opened.status_code == 200 and opened.json()["person"]["login"] == "someone", opened.text
    people = _get(reviewed, "22/diary/insights/people", days="30").json()["people"]["accounts"]
    assert people and all(account["page"] is True for account in people), people
    # NOTHING ELSE CHANGES FOR THEM: they do not read who was named, and they write no setting
    assert reviewed.settings(reviewed.token, 22).json()["person_pages"] is None
    refused(reviewed.change(reviewed.token, 22, {"person_pages": {"viewers": []}}), 403, "forbidden")
    assert _stored(db, 22) == ["MERT", "mona"], "the refused save wrote nothing"
    # NO LONGER NAMED: the page is nobody's to them again
    records.update_installation_settings(db, 22, person_page_viewers=["mona"])
    refused(_get(reviewed, "22/diary/people/someone"), 404, "not_found")
    people = _get(reviewed, "22/diary/insights/people", days="30").json()["people"]["accounts"]
    assert [account["page"] for account in people] == [False] * len(people)


# ---- the account owner's setting -------------------------------------------------------------------------------------


def test_the_owner_reads_and_names_who_else_may_open_a_person_s_page(db):
    the, token = _signed_in(db)
    read = the.settings(token, 21)
    assert read.json()["person_pages"] == {"viewers": [], "most": records.PERSON_PAGE_VIEWERS_MOST}
    saved = the.change(token, 21, {"person_pages": {"viewers": ["@mona", " Lisa ", "MONA", "emu_user"]}}, if_match=read.headers["etag"])
    assert saved.status_code == 200, saved.text
    assert saved.json()["person_pages"]["viewers"] == ["emu_user", "Lisa", "mona"], \
        "each as typed, without the @ and the spaces, once an account however cased (the first spelling), in the alphabet's order"
    assert saved.json()["changed"] == ["person_pages.viewers"] and saved.headers["etag"] != read.headers["etag"]
    assert _stored(db, 21) == ["emu_user", "Lisa", "mona"]
    assert the.settings(token, 21).json()["person_pages"]["viewers"] == ["emu_user", "Lisa", "mona"]
    # THE SAME PEOPLE IN ANOTHER ORDER AND ANOTHER CASE MOVE NOTHING, and file nothing
    same = the.change(token, 21, {"person_pages": {"viewers": ["MONA", "lisa", "Emu_User"]}})
    assert same.status_code == 200 and same.json()["changed"] == [] and _stored(db, 21) == ["emu_user", "Lisa", "mona"]
    # A SAVE OVER SETTINGS THAT MOVED IS REFUSED, as every save of the account's is
    refused(the.change(token, 21, {"person_pages": {"viewers": ["zed"]}}, if_match=read.headers["etag"]), 412, "precondition_failed")
    # A SAVE THAT NAMES SOMETHING ELSE LEAVES THEM AS THEY ARE
    assert the.change(token, 21, {"lang": "tr"}).json()["person_pages"]["viewers"] == ["emu_user", "Lisa", "mona"]
    # NOBODY IS STORED AS NULL, whether written as an empty list or as null
    for nobody in ([], None):
        records.update_installation_settings(db, 21, person_page_viewers=["mona"])
        cleared = the.change(token, 21, {"person_pages": {"viewers": nobody}})
        assert cleared.json()["person_pages"]["viewers"] == [] and cleared.json()["changed"] == ["person_pages.viewers"]
        assert _stored(db, 21) is None
    rows = [(login, action, before, after) for login, _id, action, _target, before, after in _actions(db, 21)
            if "person_page_viewers" in (after or {})]
    assert rows[0] == (ME, "settings", {"person_page_viewers": None}, {"person_page_viewers": ["emu_user", "Lisa", "mona"]})
    assert rows[-1][2:] == ({"person_page_viewers": ["mona"]}, {"person_page_viewers": None}) and len(rows) == 3, rows


def test_only_an_owner_names_them_and_a_member_is_not_told_who_they_are(db):
    the, token = _signed_in(db)
    records.update_installation_settings(db, 22, person_page_viewers=["mona"])
    assert records.who_may_open_person_pages(db, 22) == ("mona",) and records.who_may_open_person_pages(db, 21) == ()
    assert records.who_may_open_person_pages(db, 999) == (), "an account with no row named nobody"
    refused(the.change(token, 22, {"person_pages": {"viewers": [ME]}}), 403, "forbidden")
    assert _stored(db, 22) == ["mona"]
    member = the.settings(token, 22)
    assert member.json()["person_pages"] is None and "etag" not in member.headers
    assert the.settings(token, 21).json()["person_pages"] is not None, "control: the owner of another account reads its own"


@pytest.mark.parametrize("viewers, code", [
    ("mona", "invalid"), ({"a": 1}, "invalid"), ([1], "invalid"), (["a b"], "invalid"), ([""], "invalid"), (["-mona"], "invalid"),
    # the falsy ones that are not a list: `or []` read each as "nobody" and cleared the names
    ("", "invalid"), (0, "invalid"), (False, "invalid"), ({}, "invalid"),
    (["mona-"], "invalid"), (["dependabot[bot]"], "invalid"), (["m" * 40], "invalid"), (["mona", "li/sa"], "invalid"),
    ([f"user-{n}" for n in range(records.PERSON_PAGE_VIEWERS_MOST + 1)], "too_many"),
])
def test_what_is_not_a_list_of_logins_is_refused_by_name_and_nothing_is_stored(db, viewers, code):
    the, token = _signed_in(db)
    records.update_installation_settings(db, 21, person_page_viewers=["mona"])
    answer = the.change(token, 21, {"person_pages": {"viewers": viewers}, "lang": "tr"})
    refused(answer, 400, "validation_failed")
    assert answer.json()["fields"] == [{"name": "person_pages.viewers", "code": code}]
    assert _stored(db, 21) == ["mona"] and settings_writes.account_knobs(db, 21, lock=False)["lang"] is None, \
        "the save is refused whole"


def test_the_longest_list_and_the_longest_login_are_stored_and_an_unknown_field_is_refused(db):
    the, token = _signed_in(db)
    most = [f"user-{n}" for n in range(records.PERSON_PAGE_VIEWERS_MOST)]
    assert the.change(token, 21, {"person_pages": {"viewers": most}}).status_code == 200
    assert len(_stored(db, 21)) == records.PERSON_PAGE_VIEWERS_MOST
    assert the.change(token, 21, {"person_pages": {"viewers": ["m" * 39, "a", "a1-b_c"]}}).json()["person_pages"]["viewers"] == [
        "a", "a1-b_c", "m" * 39]
    answer = the.change(token, 21, {"person_pages": {"viewers": ["mona"], "teams": ["core"]}})
    refused(answer, 400, "unknown_field")
    assert answer.json()["fields"] == [{"name": "person_pages.teams", "code": "unknown"}]
    refused(the.change(token, 21, {"person_pages": ["mona"]}), 400, "validation_failed")


# ---- the two things beside the API that read the knob ------------------------------------------------------------------------


def test_the_audit_feed_words_the_knob_and_its_names_and_nobody_as_nobody():
    assert admin_audit.setting_label("person_page_viewers") == "person page readers"
    assert admin_audit.setting_label("no_such_knob") != admin_audit.setting_label("person_page_viewers"), "control: the fallback"
    assert admin_audit.settings_value("person_page_viewers", ["Lisa", "mona"]) == "Lisa, mona"
    assert admin_audit.settings_value("person_page_viewers", None) == "nobody"
    assert admin_audit.settings_value("lang", None) != "nobody", "control: another knob's NULL is said its own way"
    said = admin_audit._account_settings({"person_page_viewers": None}, {"person_page_viewers": ["Lisa", "mona"]})
    assert "Lisa, mona" in said and "nobody" in said and "person page readers" in said.lower(), said
