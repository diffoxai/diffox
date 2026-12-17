"""`block.leaving`: which of an old block's comments may go, the one decision the move and the operator tool both ask.

Each rule is held here over plain facts, with nothing read and nothing written; `test_one_block_on_the_page` holds the
move's page around it and the operator tool's own test drives the move and the tool over one page to show
they decide alike. A row is a comment as GitHub lists it: an id and a body ending in its fingerprint marker.
"""
from __future__ import annotations

from diffox.service import block
from diffox.service.thumbs import GONE


def _marker(n: int) -> str:
    return f"{n:012x}"


def _row(comment_id, n) -> dict:
    return {"id": comment_id, "body": f"finding {n}\n\n<!-- diffox:f={_marker(n)} -->"}


_NOTHING = {"up": 0, "down": 0}


# --- one re-post pairs one old comment -------------------------------------------------------------------------------

def test_each_re_post_pairs_one_old_comment_by_marker():
    got = block.leaving([1, 2], reposts=[(1, _marker(1)), (2, _marker(2))], listed=[_row(20, 2), _row(10, 1)])

    assert got.paired == {1: 10, 2: 20} and got.stay == {} and got.go == [1, 2]


def test_two_old_copies_of_one_finding_and_one_re_post_let_one_go_the_first_named():
    got = block.leaving([1, 3], reposts=[(1, _marker(1)), (3, _marker(1))], listed=[_row(10, 1)])

    assert got.paired == {1: 10} and got.stay == {3: block.NO_REPOST} and got.go == [1]


def test_the_re_posts_pair_in_the_order_each_side_is_given():
    """`reposts` in the order the caller pairs them, `listed` in the order GitHub lists them."""
    got = block.leaving([1, 3], reposts=[(3, _marker(1)), (1, _marker(1))], listed=[_row(11, 1), _row(10, 1)])

    assert got.paired == {3: 11, 1: 10}


def test_a_listed_row_with_no_marker_or_no_id_is_no_re_post():
    listed = [{"id": 10, "body": "no marker"}, {**_row(11, 1), "id": "11"}, {"body": _row(12, 1)["body"]}]

    got = block.leaving([1], reposts=[(1, _marker(1))], listed=listed)

    assert got.paired == {} and got.stay == {1: block.NO_REPOST}


def test_an_old_comment_with_no_marker_pairs_with_nothing():
    got = block.leaving([1], reposts=[(1, None)], listed=[{"id": 10, "body": "no marker"}, _row(11, 1)])

    assert got.stay == {1: block.NO_REPOST}


def test_a_comment_whose_finding_is_not_re_posted_goes_without_one():
    """A closed finding goes with its block: only a comment named in `reposts` needs a re-post to go."""
    got = block.leaving([1, 2], reposts=[(1, _marker(1))], listed=[])

    assert got.stay == {1: block.NO_REPOST} and got.go == [2]


# --- ruling 5, R4 ---------------------------------------------------------------------------------------------------

def test_a_thread_a_person_replied_to_stays_before_any_other_rule_is_asked():
    got = block.leaving([1, 2], reposts=[(1, _marker(1))], listed=[], replied={1, 2})

    assert got.stay == {1: block.REPLIED, 2: block.REPLIED} and got.go == []


def test_a_comment_the_body_links_stays_and_one_it_does_not_goes():
    body = '<a href="https://github.com/acme/widgets/pull/12#discussion_r123">see</a>'

    got = block.leaving([12, 123], reposts=[], listed=[], body=body)

    assert got.stay == {123: block.LINKED} and got.go == [12], "comment 12 is never read inside comment 123's link"


def test_a_body_not_written_yet_asks_no_link():
    body = '<a href="https://github.com/acme/widgets/pull/12#discussion_r1">see</a>'
    assert block.leaving([1], reposts=[], listed=[], body=body).stay == {1: block.LINKED}, "POSITIVE CONTROL"

    assert block.leaving([1], reposts=[], listed=[], body=None).stay == {}


def test_a_re_post_that_is_linked_still_pairs():
    """The pairing is asked of every re-post, kept or not: the move takes back the re-post of a comment that stays."""
    body = '<a href="https://github.com/acme/widgets/pull/12#discussion_r1">see</a>'

    got = block.leaving([1], reposts=[(1, _marker(1))], listed=[_row(10, 1)], body=body)

    assert got.paired == {1: 10} and got.stay == {1: block.LINKED}


# --- R1 ---------------------------------------------------------------------------------------------------------------

def test_no_readings_asks_no_reading():
    assert block.leaving([1], reposts=[], listed=[], readings=None).go == [1]


def test_a_read_that_failed_stays_and_so_does_one_never_asked():
    got = block.leaving([1, 2, 3], reposts=[], listed=[], readings={1: None, 3: _NOTHING})

    assert got.stay == {1: block.UNREAD, 2: block.UNREAD} and got.go == [3]


def test_a_comment_already_deleted_goes():
    assert block.leaving([1], reposts=[], listed=[], readings={1: GONE}).go == [1]
    assert block.leaving([1], reposts=[], listed=[], readings={1: GONE}, kept=True).go == [1]


def test_a_reaction_keeps_its_comment_unless_the_caller_keeps_the_reading():
    readings = {1: {"up": 1, "down": 0}, 2: {"up": 0, "down": 2}, 3: _NOTHING}

    nowhere = block.leaving([1, 2, 3], reposts=[], listed=[], readings=readings)
    recorded = block.leaving([1, 2, 3], reposts=[], listed=[], readings=readings, kept=True)

    assert nowhere.stay == {1: block.REACTED, 2: block.REACTED} and nowhere.go == [3]
    assert recorded.stay == {} and recorded.go == [1, 2, 3], "the move: each reading reaches the record first"


def test_each_rule_is_asked_in_its_order():
    """The first rule that keeps a comment is the reason given: a reply, then the pairing, then a link, then R1."""
    body = '<a href="https://github.com/acme/widgets/pull/12#discussion_r2">x</a>#discussion_r3 #discussion_r5'

    got = block.leaving([5, 4, 3, 2, 1], reposts=[(1, _marker(1)), (2, _marker(2)), (5, _marker(5))],
                        listed=[_row(20, 2)], replied={1}, body=body, readings={3: {"up": 1, "down": 0}, 4: None})

    assert got.stay == {5: block.NO_REPOST, 4: block.UNREAD, 3: block.LINKED, 2: block.LINKED, 1: block.REPLIED}
    assert list(got.stay) == [5, 4, 3, 2, 1], "in the order the comments were given"


def test_what_goes_is_in_the_order_given():
    got = block.leaving([3, 1, 2], reposts=[], listed=[], readings={3: _NOTHING, 1: GONE, 2: _NOTHING})

    assert got.go == [3, 1, 2]
