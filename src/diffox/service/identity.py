"""What a queued delivery says it is about: installation, repository, pull request, SHA.

WHY A MODULE OF ITS OWN AND NOT A FUNCTION IN `webhook.py`. That module imports
`psycopg`, `fastapi` and `starlette` at module scope. A worker serves nothing, and making
it drag in a web server to read four fields out of a JSON body is the dependency
`states.py` was carved out to avoid — the same reach turned `test_reconcile.py`
into a COLLECTION ERROR and took the whole suite off CI. So THIS MODULE IMPORTS NOTHING
beyond the standard library and `verify._field`, whose own imports are `hashlib`, `hmac`
and `typing`.

WHAT IT DOES NOT DO: routing. `webhook.route_of` decided whether this delivery was worth
queuing — draft, allowlist, bot loop, mention versus verdict — and it decided that once,
before the row was committed. Asking those questions again here would put a second
authority on a decision the record already holds, and the two would answer differently
the day one of them changed. This reads identity out of a body that has ALREADY been
routed.

🔴 `head_sha` IS OPTIONAL, AND THAT IS THE MENTION PATH RATHER THAN A LOOSE TYPE. An
`issue_comment` payload carries no head SHA — `webhook.py` states it three times and its
mention branch returns a route with no identity at all — so a mention names a pull
request without naming a commit, and resolving one costs a GitHub call the front door is
forbidden to make inside its ten seconds. `None` here means "the payload does not know",
which a caller must resolve; it never means "there is no head".
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from diffox.service.verify import _field

#: `pull_request` events name a commit; `issue_comment` events name only a pull request.
#: `pull_request_review_comment` — a reply in a finding's thread — carries the pull
#: request WITH its head and base, so a mention typed there needs no resolving call.
_EVENT_PATHS = {
    "pull_request": (("pull_request", "number"), ("pull_request", "head", "sha"),
                     ("pull_request", "base", "ref")),
    "issue_comment": (("issue", "number"), None, None),
    "pull_request_review_comment": (("pull_request", "number"), ("pull_request", "head", "sha"),
                                    ("pull_request", "base", "ref")),
    # A THREAD RESOLVED OR OPENED AGAIN (`states.KIND_REDRAW`): the same `pull_request` object a reply under it carries.
    "pull_request_review_thread": (("pull_request", "number"), ("pull_request", "head", "sha"),
                                   ("pull_request", "base", "ref")),
}


@dataclass(frozen=True)
class ReviewTarget:
    """The pull request a delivery is about, and the commit if the payload named one."""

    installation_id: int
    repo: str
    pr: int
    head_sha: Optional[str]
    #: 🔴 THE BRANCH THE PULL REQUEST IS AGAINST, and it is not optional decoration.
    #: `prepare --base` takes a ref, and the handler used to pass `origin/HEAD` — the
    #: clone's DEFAULT branch. For a pull request against anything else that diffs the
    #: head against `main`, so every commit on the real base reads as part of the change
    #: — on this repository's own `dev`-based pull requests, everything `dev` happens to
    #: be ahead by, reviewed as if the author had written it. The count is deliberately
    #: not written here: it moves with every merge, and a comment naming it would be
    #: wrong within the day (`git rev-list --count main..dev` is the answer at any
    #: moment).
    #: `None` on the mention path for `head_sha`'s reason — the payload does not know.
    base_ref: Optional[str] = None
    #: THE SIZE OF THE CHANGE AS GITHUB COUNTS IT, from the pull request payload — known
    #: before anything is cloned, so the placeholder can say it without spending a call.
    #: `None` on the mention path (the payload has no `pull_request`) and on any payload
    #: whose count is not a non-negative int: an absent size is not a zero-file change.
    changed_files: Optional[int] = None
    additions: Optional[int] = None
    deletions: Optional[int] = None
    #: THE AUTHOR'S OWN WORDS: the pull request's title and body as the payload carried them,
    #: read here for the size's reason — they are already in hand, so the engine is told what
    #: the change is for without a call. Every measured arm was given them
    #: (`prepare.describe`); the hosted worker gave the engine nothing until these existed.
    #: `None` means the payload did not say, never "the author wrote nothing".
    #:
    #: NOT IN `repr` AND NOT IN `==`. The body is up to 65,536 characters of someone else's
    #: text, and a target printed into the journal must not carry it; and two targets naming
    #: one pull request at one head are one target, whatever the description said that day.
    title: Optional[str] = field(default=None, repr=False, compare=False)
    body: Optional[str] = field(default=None, repr=False, compare=False)
    # Stable across a rename; optional for stored deliveries from before this field was used.
    repository_id: Optional[int] = field(default=None, compare=False)
    #: THE BRANCH THE PULL REQUEST COMES FROM, AND WHETHER IT LIVES IN ANOTHER REPOSITORY: what a release round is
    #: recognised by (`release_round.of`, through the diary's `diary.is_release`), read by `head_of`. `None` when the
    #: payload does not say, and a mention never does until `pulls.resolved` reads the pull request. Out of `==` because
    #: a target read off a delivery and the same one resolved for a mention are one target whether or not the payload said.
    head_ref: Optional[str] = field(default=None, compare=False)
    cross_repository: Optional[bool] = field(default=None, compare=False)
    #: WHO OPENED THE PULL REQUEST, by login, as the object that carries its number names it (`user.login` of the
    #: `pull_request`, or of the `issue` a comment is on, which for a pull request IS it): what the cost screen files a
    #: review's cost under (`records.record_author`). `None` where the payload does not say. Out of `==` for `head_ref`'s
    #: reason.
    author: Optional[str] = field(default=None, compare=False)

    def split(self) -> tuple[str, str]:
        """`owner`, `name` — ONE split, because they are one fact.

        `owner` and `name` each used to run their own `partition("/")`. Two halves of
        one operation derived from two expressions is how the halves come to disagree —
        the same argument `prepare` lost when it took its diff from the merge base and
        its file contents from the branch tip. The expression lives once here.
        """
        owner, _, name = self.repo.partition("/")
        return owner, name

    @property
    def owner(self) -> str:
        """`repository.full_name` is `owner/name`; callers building API paths need both."""
        return self.split()[0]

    @property
    def name(self) -> str:
        return self.split()[1]


def _repository_id(payload: object) -> Optional[int]:
    """`repository.id` when it is a positive `int` (a `bool` is not one), else `None`."""
    value = _field(payload, "repository", "id")
    return value if type(value) is int and value > 0 else None


def head_of(pull: object, repo: str) -> tuple[Optional[str], Optional[bool]]:
    """`(head_ref, cross_repository)` as one pull request object names them, against `repo`, the `owner/name` the
    delivery is about.

    ONE READING FOR THE TWO PLACES THAT HOLD THE OBJECT: a delivery's `pull_request` (`target_of`) and the REST answer a
    mention is resolved with (`pulls.resolved`) are the same object, and two copies of "is this a fork" would be two
    answers to one question. The comparison is the front door's (`webhook.route_of` tells a fork by
    `head.repo.full_name != repository.full_name`). Each half is `None` when the object does not name it: a deleted
    fork's `head.repo` is `null`.
    """
    ref = _field(pull, "head", "ref")
    home = _field(pull, "head", "repo", "full_name")
    return (ref if isinstance(ref, str) and ref else None,
            home != repo if isinstance(home, str) and home else None)


def _identity(payload: object) -> Optional[tuple[int, str]]:
    """The installation id and `owner/name` in `payload`, or `None` when either is absent or
    wrong-typed.

    ONE FUNCTION FOR EVERY EVENT KIND, because these two checks are the part of an identity
    that does not depend on the event: `target_of` (a pull request) and `push_of` (a push)
    both read a body that names an installation and a repository, and two hand-written
    copies of "what is a usable installation id" are the duplication CLAUDE.md calls the
    defect. `None` RATHER THAN A PARTIAL IDENTITY, for the reason `target_of` gives.
    """
    installation_id = _field(payload, "installation", "id")
    repo = _field(payload, "repository", "full_name")
    if (
        not isinstance(installation_id, int)
        or isinstance(installation_id, bool)
        or installation_id <= 0
    ):
        # `bool` is an `int` in Python and `installation.id` is never `True`. Excluded
        # explicitly because a JSON `true` would otherwise become installation 1.
        #
        # AND `<= 0` FOR THE SAME REASON `pr` HAS IT, which this check was missing until
        # the two were read side by side. A zero or negative id is the
        # right shape's neighbour — it is an `int`, it is not a `bool`, and it reaches
        # `SELECT status FROM installations WHERE installation_id = %s` and every API
        # path built from this identity. GitHub installation ids are positive; nothing
        # downstream is improved by carrying one that is not.
        return None
    if not isinstance(repo, str) or repo.count("/") != 1 or not all(repo.split("/")):
        # Exactly one slash, both halves non-empty: this string is interpolated into API
        # paths, and `""`, `"owner"` or `"a/b/c"` each produce a URL that means something
        # else rather than an error.
        return None
    return installation_id, repo


def target_of(event: str, payload: object) -> Optional[ReviewTarget]:
    """The identity in `payload`, or `None` when any part of it is absent or wrong-typed.

    `None` RATHER THAN A PARTIAL TARGET. Three of these four fields are enough to build a
    plausible-looking API path that reads somebody else's repository, so a missing
    installation id must not be filled in from context and a `pr` that arrived as a
    string must not be coerced. Every check is `isinstance`, for the reason `route_of`
    gives about the guid: the value that most plausibly arrives here by mistake is the
    right shape's neighbour, and truthiness would let it through.
    """
    paths = _EVENT_PATHS.get(event)
    if paths is None:
        return None
    number_path, sha_path, base_path = paths

    identity = _identity(payload)
    if identity is None:
        return None
    installation_id, repo = identity
    number = _field(payload, *number_path)
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        return None

    head_sha: Optional[str] = None
    if sha_path is not None:
        value = _field(payload, *sha_path)
        if not isinstance(value, str) or not value:
            return None
        head_sha = value

    base_ref: Optional[str] = None
    if base_path is not None:
        value = _field(payload, *base_path)
        # A missing base is NOT fatal here: `pulls.resolved` fetches the pull request for
        # a mention anyway and can fill it in. What must not happen is defaulting it to
        # the clone's HEAD, which is the wrong diff rather than a missing one.
        if isinstance(value, str) and value:
            base_ref = value

    size: dict = {}
    for name in ("changed_files", "additions", "deletions"):
        value = _field(payload, "pull_request", name) if sha_path is not None else None
        size[name] = (value if isinstance(value, int) and not isinstance(value, bool)
                      and value >= 0 else None)

    # THE OBJECT THAT CARRIES THE NUMBER CARRIES THE WORDS: `pull_request` on the two pull
    # request events, `issue` on a comment — and for a comment on a pull request that issue
    # IS the pull request, body and all. Read off `number_path` rather than a second
    # event-keyed table, so an event added above cannot be given a number and no words.
    # Anything that is not a string is absent: a JSON `null` body is the common case.
    words: dict = {}
    for name in ("title", "body"):
        value = _field(payload, number_path[0], name)
        words[name] = value if isinstance(value, str) else None
    # The head's branch and home off the same object: a comment's `issue` names neither.
    head_ref, cross_repository = head_of(_field(payload, number_path[0]), repo)
    # AND WHO OPENED IT, OFF THE SAME OBJECT TOO: a comment's `issue` is the pull request, so its `user` is its author and
    # not the commenter's (who is `comment.user`).
    opener = _field(payload, number_path[0], "user", "login")
    return ReviewTarget(
        repository_id=_repository_id(payload), installation_id=installation_id, repo=repo, pr=number, head_sha=head_sha,
        base_ref=base_ref, head_ref=head_ref, cross_repository=cross_repository, **size, **words,
        author=opener if isinstance(opener, str) and opener else None,
    )


def _head_job_id(kind: str, target: ReviewTarget) -> str:
    """`<kind>:<installation>:<repo>:<pr>:<head>` — the id of a job about one head of one
    pull request. `_head_named_by` reads it back; nothing else spells the shape.

    🔴 THE HEAD LIVES IN THE ID BECAUSE THE BODY CANNOT CARRY IT. These jobs carry a moved
    delivery's own bytes — what GitHub signed, never rewritten — and the head those bytes
    name is the one that is gone, or, down a chain of follow-ups, an older one still.
    """
    if not target.head_sha:
        raise ValueError(
            f"{target.repo}#{target.pr} names no head; an id spelling `None` would queue work "
            "about a commit that does not exist"
        )
    return f"{kind}:{target.installation_id}:{target.repo}:{target.pr}:{target.head_sha}"


def _head_named_by(kind: str, delivery_id: str, target: ReviewTarget) -> Optional[str]:
    """The head `delivery_id` names, or `None` when it is not a `kind` job about the pull
    request `target` names.

    `target` IS THE ONE THE BODY NAMES, and the id must name the same installation,
    repository and pull request. They are two halves of one job, so a pair that disagrees
    answers nothing rather than a head on some other pull request. The pull request number is
    followed by the separator in the prefix, so `…:1:` cannot match an id for `…:12:`.
    """
    prefix = f"{kind}:{target.installation_id}:{target.repo}:{target.pr}:"
    if not delivery_id.startswith(prefix):
        return None
    return delivery_id[len(prefix):] or None


def follow_up_id(target: ReviewTarget) -> str:
    """The id of the job that reviews `target.head_sha`, the head that replaced a moved one
    (`states.KIND_FOLLOW_HEAD`). One per head, so two questions that hand on the same head
    queue one review."""
    return _head_job_id("follow", target)


def followed_head(delivery_id: str, target: ReviewTarget) -> Optional[str]:
    """The head a follow-up was queued to review; see `_head_named_by`."""
    return _head_named_by("follow", delivery_id, target)


def hand_on_id(target: ReviewTarget) -> str:
    """The id of the question a moved head's ending queues (`states.KIND_HAND_ON`), naming
    the head that was LEFT. One per left head, so two endings that leave the same head ask
    once."""
    return _head_job_id("hand-on", target)


def handed_on_head(delivery_id: str, target: ReviewTarget) -> Optional[str]:
    """The head a question was queued about — the one that was left; see `_head_named_by`.
    Read from the id and not the body, because a follow-up's own ending leaves the head it
    was reviewing while its body still names the first delivery's."""
    return _head_named_by("hand-on", delivery_id, target)


def target_from_body(event: str, body: bytes) -> Optional[ReviewTarget]:
    """`target_of` over the raw bytes a `queue.Delivery` carries.

    The body is what the front door stored BEFORE it checked anything, so it is bytes
    from the internet and a `JSONDecodeError` is an ordinary outcome rather than a bug —
    it is answered with `None`, the same as a payload whose fields are missing. What must
    not happen is a traceback out of a worker's handler for a body the front door already
    decided about.
    """
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return target_of(event, payload)


# ---------------------------------------------------------------------------------------------
# WHAT A PUSH NAMES. A `push` delivery is the repo diary's input, not a review's: it names a
# repository, a ref and the commits GitHub listed, and no pull request. `target_of` therefore
# answers `None` for it (`claim_next` takes a pull request's lock from `target_from_body`,
# and a push has none), and this half reads it. The shapes below were read off a real
# delivery, not imagined: `test_identity.py` names it.


@dataclass(frozen=True)
class PushedCommit:
    """One entry of a push's `commits`, as GitHub listed it.

    NO PARENT LIST, because the payload carries none: a commit entry has `id`, `tree_id`,
    `distinct`, `message`, `timestamp`, `url`, `author`, `committer` and the file lists.
    The head's parent count, which the absorb rule reads, comes from `commit_pulls`.
    Every optional is `None` when the payload did not say, never `""`.
    """

    sha: str
    #: Someone else's text, so it is kept out of the printed form of the push (`PushTarget`
    #: keeps `commits` out of `repr`, and this keeps itself out of its own).
    message: Optional[str] = field(repr=False)
    #: The ISO-8601 string as written, offset and all: `utc_offset_minutes` reads the offset
    #: later, and a parsed instant would have thrown it away.
    timestamp: Optional[str]
    author_name: Optional[str] = field(repr=False)
    #: `author.username`, the GitHub login; absent when the commit's email maps to no account.
    author_login: Optional[str]


@dataclass(frozen=True)
class PushTarget:
    """A push: the repository, the ref, the commits and who pushed them."""

    installation_id: int
    repository_id: int
    repo: str
    ref: str
    default_branch: Optional[str]
    #: `deleted` is the payload's own flag and must be a JSON boolean: a push whose flag is
    #: missing is refused, because reading an absent flag as `False` would record a deletion
    #: as an ordinary push of the zero id.
    deleted: bool
    after: str
    #: `repository.pushed_at`, epoch seconds on a push (an ISO string on other events, which
    #: this does not read), as an aware UTC instant. `None` when it is not a number.
    pushed_at: Optional[datetime]
    #: `sender.login`. `pusher` holds only a name and an email.
    pusher_login: Optional[str]
    #: The messages are someone else's words, so the tuple stays out of any printed push.
    commits: tuple[PushedCommit, ...] = field(repr=False)
    #: THE COMMIT THE PUSH LEFT THE REF AT, or `None` when the payload does not name one.
    #: `head_commit.id`; on a BRANCH push without it, `after`. Never `after` on a tag push
    #: (an annotated tag's `after` is the tag OBJECT's id, not a commit's), and never on a
    #: deletion or an all-zeros `after` (the id GitHub writes for "no object"). Later
    #: tasks key on this as a commit sha, so a value that is not one is `None`.
    head_sha: Optional[str]
    head_timestamp: Optional[str]
    #: `before` with the all-zeros "no object" id read as `None` (a ref being created), so
    #: the old head is either a real sha or absent. Task 8 reads past the commit cap with it.
    before: Optional[str] = None
    #: GitHub's `created` and `forced` flags, JSON booleans on every real push.
    created: bool = False
    forced: bool = False

    @property
    def branch(self) -> Optional[str]:
        """`refs/heads/x` -> `x`; `None` for any other ref."""
        return _ref_tail(self.ref, "refs/heads/")

    @property
    def tag(self) -> Optional[str]:
        """`refs/tags/x` -> `x`; `None` for any other ref."""
        return _ref_tail(self.ref, "refs/tags/")


def _ref_tail(ref: str, prefix: str) -> Optional[str]:
    return ref[len(prefix):] if ref.startswith(prefix) and len(ref) > len(prefix) else None


def _text(value: object) -> Optional[str]:
    return value if isinstance(value, str) and value else None


def _is_no_object(sha: str) -> bool:
    """GitHub's "no object" id: forty zeros, `before` of a created ref and `after` of a deleted one."""
    return set(sha) == {"0"}


def _pushed_commit(entry: object) -> Optional[PushedCommit]:
    sha = _field(entry, "id")
    if not isinstance(sha, str) or not sha:
        return None
    return PushedCommit(
        sha=sha,
        message=_text(_field(entry, "message")),
        timestamp=_text(_field(entry, "timestamp")),
        author_name=_text(_field(entry, "author", "name")),
        author_login=_text(_field(entry, "author", "username")),
    )


def push_of(payload: object) -> Optional[PushTarget]:
    """The push in `payload`, or `None` when its identity, ref, `after`, `deleted` flag or
    commit list is absent or wrong-typed.

    `None` RATHER THAN A PARTIAL PUSH, as `target_of` does it: the installation and the
    repository name are checked by the same `_identity`, `repository.id` must be a positive
    `int`, and a commit entry with no usable `id` refuses the whole push instead of being
    dropped, because a recorder that silently skips a commit records a history with a hole.
    The optional parts (`default_branch`, `pushed_at`, `sender.login`, a commit's message,
    timestamp and author) are `None` when absent, and none of them refuses the push.
    """
    identity = _identity(payload)
    repository_id = _repository_id(payload)
    ref = _field(payload, "ref")
    after = _field(payload, "after")
    deleted = _field(payload, "deleted")
    created = _field(payload, "created")
    forced = _field(payload, "forced")
    entries = _field(payload, "commits")
    if (identity is None or repository_id is None or not isinstance(ref, str) or not ref
            or not isinstance(after, str) or not after or not isinstance(deleted, bool)
            or not isinstance(created, bool) or not isinstance(forced, bool)
            or not isinstance(entries, list)):
        return None
    commits = tuple(_pushed_commit(entry) for entry in entries)
    if any(commit is None for commit in commits):
        return None

    pushed_at = _field(payload, "repository", "pushed_at")
    when: Optional[datetime] = None
    if type(pushed_at) is int and pushed_at >= 0:
        when = datetime.fromtimestamp(pushed_at, timezone.utc)
    before = _text(_field(payload, "before"))
    tagged = ref.startswith("refs/tags/")
    head_commit_id = _text(_field(payload, "head_commit", "id"))
    if deleted or _is_no_object(after):
        head_sha = None
    elif tagged:
        head_sha = head_commit_id
    else:
        head_sha = head_commit_id or after
    return PushTarget(
        installation_id=identity[0], repository_id=repository_id, repo=identity[1], ref=ref,
        default_branch=_text(_field(payload, "repository", "default_branch")),
        deleted=deleted, after=after, pushed_at=when,
        pusher_login=_text(_field(payload, "sender", "login")),
        commits=commits,
        head_sha=head_sha,
        head_timestamp=_text(_field(payload, "head_commit", "timestamp")),
        before=None if before is None or _is_no_object(before) else before,
        created=created, forced=forced,
    )


def push_from_body(body: bytes) -> Optional[PushTarget]:
    """`push_of` over the raw bytes a `queue.Delivery` carries; undecodable is `None`, the
    answer `target_from_body` gives for the same reason."""
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return push_of(payload)


# ---------------------------------------------------------------------------------------------
# THE DIARY'S JOB IDS. A queue id is the job's identity: a second queue of the same id is a
# no-op, so each id spells exactly what must run once. Nothing else spells these shapes.


def diary_pr_id(installation_id: int, repository_id: int, pr: int) -> str:
    """One job per merged pull request of one repository."""
    return f"diary-pr:{installation_id}:{repository_id}:{pr}"


def diary_settle_id(installation_id: int, repository_id: int, after: str, n: int = 0) -> str:
    """One settle per pushed head; round `n` of a settle that found more due rows than one
    pass takes carries `:{n}` and the first round does not."""
    if not after:
        raise ValueError(
            f"repository {repository_id} settle names no pushed head; an id without one "
            "would collide with every other settle of that repository"
        )
    base = f"diary-settle:{installation_id}:{repository_id}:{after}"
    return f"{base}:{n}" if n > 0 else base


def diary_start_id(installation_id: int, key: Optional[str] = None) -> str:
    """One start per installation, or per `key` when a caller needs a second."""
    base = f"diary-start:{installation_id}"
    return base if key is None else f"{base}:{key}"


def diary_backfill_id(installation_id: int, repository_id: int, chunk: int) -> str:
    """One backfill job per chunk of one repository's history."""
    return f"diary-backfill:{installation_id}:{repository_id}:{chunk}"


def diary_summary_id(installation_id: int, repository_id: int, sha: str, row_kind: str) -> str:
    """One summary job per recorded change: the commit and the kind of row it is, because a commit a pull request later
    took over is a different change with a different summary."""
    return f"diary-summary:{installation_id}:{repository_id}:{sha}:{row_kind}"


def console_ask_id(question_id: int) -> str:
    """One job per question asked in the console (`ask_store.ask`): the question's own id, so a question is answered
    once however often its row is queued."""
    return f"console-ask:{int(question_id)}"


def console_scan_id(scan_id: int) -> str:
    """One job per security scan of one repository (`scan_store.queue_scan`): the scan's own id, so a scan runs once
    however often its row is queued."""
    return f"console-scan:{int(scan_id)}"


def console_code_scan_id(scan_id: int) -> str:
    """One job per code scan of one repository (`code_scan_store.queue_code_scan`): the scan's own id, so a scan runs, and
    is paid for, once however often its row is queued."""
    return f"console-code-scan:{int(scan_id)}"


def console_scan_start_id(installation_id: int, key: str) -> str:
    """One job that queues a scan of every repository of an installation, per `key`: the installation webhook's delivery
    id when GitHub sent one, the UTC day when the hourly errand found an installation never scanned."""
    return f"console-scan-start:{int(installation_id)}:{key}"
