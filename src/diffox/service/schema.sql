-- The receiving half's whole record. Design §7: "a field not recorded today cannot be
-- produced later", which is why this file is the most expensive half of that spec.
--
-- EVERY CONSTRAINT HERE NAMES THE FAILURE THAT BOUGHT IT. Design §7.2 calls its six
-- rules binding; each one is a constraint or a column below and never a convention,
-- because a convention is a rule that the next writer in a hurry does not read.
--
-- IT IS A BOOTSTRAP AND NOT A MIGRATION SYSTEM, and saying so is the honest half.
-- `CREATE TABLE IF NOT EXISTS` makes `migrate()` idempotent — `diffox-migrate` may be
-- run again at any time and the second run must be a no-op rather than an error — but it
-- applies
-- NOTHING to a table that already exists. The first schema change that alters an
-- existing column needs a real migration; adding one here and expecting it to land is
-- the silent-no-op class this repository already pays for elsewhere.
--
-- POSTGRES 15 IS THE FLOOR, for one clause: `UNIQUE NULLS NOT DISTINCT` on `outcomes`.
-- `diffox.service.db._require_supported` refuses an older server by name, because
-- what 14 says instead is `syntax error at or near "NOT"`, which reads as a typo in
-- this file and is not one.


-- Who is installed, and whether we are allowed to spend anything on them.
CREATE TABLE IF NOT EXISTS installations (
    installation_id  bigint PRIMARY KEY,
    account_login    text NOT NULL,
    account_id       bigint,
    -- 'pending' BY DEFAULT, and the default is the allowlist. Design §4.4: a pending
    -- installation is RECORDED and nothing runs and no comment is written. A default
    -- that authorised would make an install into an authorisation, and the beta's cost
    -- control is that it is not one. A text state and not a boolean: 'pending',
    -- 'allowed' and 'blocked' are three answers and a boolean can hold two.
    --
    -- 🔴 THIS COMMENT NAMED THE MIDDLE VALUE `active` WHILE `webhook.ALLOWED_STATUS`
    -- COMPARED AGAINST 'allowed'. §4.4 is unambiguous and says allowed; the comment was
    -- the wrong half. It mattered more than a typo usually does, because nothing on this
    -- branch WRITES an installations row — a human sets this column by hand until §4
    -- ships, so this comment IS the operating instruction. An operator following it typed
    -- the other word, the column had no CHECK and took it, and every delivery from a
    -- customer who was on the allowlist answered 202 `not_allowed` while their reviews
    -- silently never ran.
    --
    -- THE CHECK IS WHY IT CANNOT COME BACK. A comment is a rule the next writer in a
    -- hurry does not read; a constraint is one Postgres enforces. Same argument
    -- `queue.Outcome` makes for its two constructors: invalid by construction beats
    -- invalid caught. The wrong word is deliberately not written as a SQL literal
    -- anywhere in this file, so that the only quoted values here are the ones that work.
    status           text NOT NULL DEFAULT 'pending'
        CONSTRAINT installations_status_is_one_of_the_three
        CHECK (status IN ('pending', 'allowed', 'blocked')),
    -- NULLABLE, and `diffox.service.settings.Settings.default_lang` is what a NULL
    -- falls back to. A column defaulted to 'tr' here would send a stranger's pull
    -- request a Turkish review and report no error at all — the silent fallback
    -- `CLAUDE.md` calls a record of the wrong thing. NULL says "this installation has
    -- not chosen", which is a different fact from "this installation chose English".
    lang             text,
    -- 🔴 NO READER SINCE 2026-09-21, AND NOT DROPPED YET. The setting it held reached the
    -- engine as `DIFFOX_SUMMARY` and nothing read it: the one reader was
    -- `tools/ci/change_diagram.py`, which is not in the wheel and retired with the Actions
    -- path. It left the console, the panel and `records`; the column stays for the
    -- rollback, by the `privacy` deferral's argument further down this file.
    summary_mode     text,
    installed_at     timestamptz NOT NULL DEFAULT now(),
    -- NULL while the App is still installed. Not a boolean `uninstalled`: the moment
    -- is worth keeping and a flag throws it away.
    uninstalled_at   timestamptz
);


-- 🔴 THE DELIVERY ROW IS THE QUEUE. There is no second queue component, because the
-- raw body is already written before anything else can reject it (§5.1) and a second
-- record of the same fact is two records that can disagree. Task 5 claims work out of
-- this table with `SELECT ... FOR UPDATE SKIP LOCKED`.
--
-- WHY THE BODY IS WRITTEN FIRST AT ALL: GitHub retries NOTHING. A response slower than
-- ten seconds is a delivery counted as failed, manual re-delivery reaches three days
-- back, and after that the review is lost for good. A delivery we go on to REFUSE is
-- still a delivery that happened, and Task 6's reconciliation scan reads this table.
CREATE TABLE IF NOT EXISTS webhook_deliveries (
    -- `X-GitHub-Delivery`. The primary key IS the replay guard (§5.4): the same
    -- delivery arriving twice inserts one row, and no `if exists` check is involved,
    -- because a check and an insert are two statements with a race between them.
    --
    -- 🔴 OPEN QUESTION, RECORDED HERE BECAUSE THIS IS WHERE THE DECISION LIVES: GitHub
    -- documents this value as "shared with all deliveries for all installations that
    -- correspond to this event", and a redelivered attempt reuses it. So the guid is an
    -- EVENT identity, not a delivery identity, and as the primary key it silently
    -- collapses two genuinely distinct deliveries that share one — the second inserts
    -- nothing, and Task 6's scan then reads it as already recorded and never asks for
    -- it. That is a false negative in the one comparison the scan exists to make.
    -- It is written and not fixed: the fix is a surrogate key plus a uniqueness rule
    -- over (guid, installation), which changes the replay guard above, and no delivery
    -- observed so far has shown the collapse happening. `reconcile._collapse` handles
    -- the half that is fixable without touching this key — one ask per guid instead of
    -- one per listed attempt.
    delivery_id      text PRIMARY KEY,
    event            text,
    action           text,
    -- 🔴 WHAT THIS DELIVERY IS (§4.2): 'review', 'mention' or 'verdict'. WRITTEN BY THE
    -- FRONT DOOR AT THE MOMENT IT PROMOTES THE ROW, and NULL on every row that was never
    -- promoted — a `no_trigger` delivery was routed to nothing, and NULL says that
    -- rather than a default saying something else.
    --
    -- THIS COLUMN EXISTS BECAUSE THE ALTERNATIVE WAS A CLAIM THAT WAS NOT TRUE. The
    -- design was for the worker to RECOMPUTE the kind with `webhook.route_of`, on the
    -- argument that it is "a pure function of the stored body and the event, both of
    -- which this table already holds". It is not: `route_of` takes a third input, the
    -- App's `@`-handle, which is a deployment fact stored in no column — so the same row
    -- answers `mention` to the front door and `verdict` (or "no work at all") to a worker
    -- that does not hold the handle, and vice versa. Both directions cost money: a
    -- vanished review request behind a `done` row, or a full review nobody authorised
    -- and no cap counted.
    --
    -- One authority, written once, read by whoever claims the row. `CREATE TABLE IF NOT
    -- EXISTS` applies nothing to a table that already exists, so this reaches only
    -- databases created from this file forward — which is all of them today, because §4
    -- has not registered the App and no deployment holds this table yet.
    kind             text,
    -- 🔴 bytea, NOT text AND NOT jsonb. The HMAC is computed over the raw bytes GitHub
    -- sent, before any JSON parse (§5.3): text would take the bytes through the
    -- connection encoding and jsonb would re-serialise them — different whitespace,
    -- different key order, a signature that no longer verifies. What is stored has to
    -- be what was signed — until `body_forgotten_at` (below) says it no longer is.
    body             bytea NOT NULL,
    -- NULL until the signature has been CHECKED, and never `false` meanwhile. "we have
    -- not looked" and "we looked and it was forged" are two facts, and the row is
    -- written before the check happens, so there is a real moment when the honest
    -- answer is neither true nor false.
    signature_ok     boolean,
    received_at      timestamptz NOT NULL DEFAULT now(),
    -- The processing state, and it is what Task 5's claim walks. It is not a
    -- measurement, so a default is right here.
    --
    -- 🔴 'received' AND NOT 'pending', AND THE SENTENCE THAT STOOD HERE — "'pending' is
    -- the state a row is born in" — WAS THE DEFECT WRITTEN DOWN. This row is committed
    -- before the signature has been checked, so a row born in the state Task 5's claim
    -- walks is a delivery a worker takes before the front door has checked anything;
    -- `webhook.STATE_RECEIVED` carries the reproduction. The handler NAMES the state in
    -- its own INSERT rather than leaning on this default, because this file is a
    -- bootstrap and a changed DEFAULT reaches no table that already exists — so this
    -- line records what a row is born as and is never what enforces it.
    state            text NOT NULL DEFAULT 'received'
        -- 🔴 THE CHECK `states.py` SAID WAS ALREADY HERE. Its docstring closed with
        -- "`schema.sql` owns the column's CHECK, which is what actually refuses a value
        -- outside it" while this column refused nothing — a module documenting a
        -- guarantee that did not exist, which is the same shape as the `installations`
        -- comment forty lines up that a CHECK later made true; the sentence is what made it a
        -- defect rather than an omission.
        --
        -- FIFTEEN VALUES, NOT TWELVE. The proposed fix named twelve and dropped
        -- `db_timeout`, `db_unavailable` and `replay`. Applying it would have been
        -- WORSE THAN NO CONSTRAINT: those three are what the front door writes when the
        -- database is the thing that failed, so a delivery that timed out would have
        -- been refused the row recording that it timed out. A constraint is only as
        -- good as the count behind it, and the count came from `states.py`, not prose.
        --
        -- `test_the_state_vocabulary_is_one_list.py` compares this list to
        -- that module's constants AS TEXT, with no import and no database, so it runs on
        -- CI where six of seven service modules do not. A drift guard that only runs
        -- where the extra is installed guards the one machine that was never the risk.
        CONSTRAINT webhook_deliveries_state_is_known
        CHECK (state IN (
            'received', 'pending', 'forged', 'bot_loop', 'not_allowed', 'no_key',
            'unknown_installation', 'installation_recorded', 'merge_recorded', 'capped',
            'no_trigger', 'outsider',
            'duplicate', 'db_timeout', 'db_unavailable', 'replay', 'claimed', 'done',
            'failed'
        )),
    claimed_at       timestamptz,
    claimed_by       text,
    -- `DEFAULT 0` DELIBERATELY, and it is not the rule-3 exception it looks like. Rule
    -- 3 is about a MEASURED field — one where 0 and "nobody asked" are different
    -- answers and a default erases the difference. This counter is written by the
    -- service about its own behaviour: a row nobody has attempted has been attempted
    -- zero times, and that is knowledge rather than absence.
    attempts         integer NOT NULL DEFAULT 0,
    last_error       text,
    processed_at     timestamptz
);

-- The rows a worker can still claim, by arrival. `queue.claim_next` filters on `state` and
-- sorts review kinds before diary kinds, then by `received_at`, under `SKIP LOCKED`: this
-- index serves the filter and the age order within it, and the leading kind term is a sort
-- of the claimable rows, which is the queue's waiting work and not the whole table.
CREATE INDEX IF NOT EXISTS webhook_deliveries_claimable
    ON webhook_deliveries (state, received_at);


-- One review, and the row that says a review happened at all.
CREATE TABLE IF NOT EXISTS reviews (
    -- 🔴 RULE 2: text, and the PRIMARY KEY, and never a serial. `publish_rows.py`
    -- refuses to file a row under an invented identity (`ReviewIdMissing`); a serial
    -- primary key INVENTS one for every insert and loses that refusal silently — the
    -- row files, under an id that names no run. NOT NULL and UNIQUE come with the
    -- primary key rather than being asserted beside it.
    review_id        text PRIMARY KEY,
    -- NO FOREIGN KEY to `installations`, deliberately. A webhook can arrive for an
    -- installation this service never recorded — installed while the service was down,
    -- or restored from a backup taken before it — and an FK would REJECT that review
    -- row. With no retry from GitHub (§5.1) a rejected row is a lost review, which is
    -- the one failure this whole table exists to prevent. The join is done at read
    -- time and a missing installation reads as what it is.
    installation_id  bigint NOT NULL,
    repo             text NOT NULL,
    pr               integer NOT NULL,
    head_sha         text NOT NULL,
    -- 🔴 RULE 4: NOT NULL, on every review, including the ones that publish nothing.
    -- The absence of capture rows does NOT mean "no review ran": a review that
    -- publishes nothing writes no capture file at all, so the funnel is the only thing
    -- that separates a clean diff from an outage. This is the record-of-the-wrong-thing
    -- class `CLAUDE.md` names as the most expensive in the repository — `findings: []`
    -- plus `corridor: {}` was byte-identical for a clean diff and thirteen dead lens
    -- calls.
    funnel           jsonb NOT NULL,
    -- 🔴 RULE 3 FROM HERE DOWN: every measured column is NULLABLE and carries NO
    -- `DEFAULT 0`. `dashboard.py` was written to tell "there is no collect.json" from
    -- "collect.json says 0"; `report_payload` says None if nobody asked and an int if
    -- somebody did, never 0 for "not measured"; `usage_report` writes null plus a note
    -- rather than `dollars: 0.0`. `lens_failures integer DEFAULT 0` would destroy that
    -- distinction on the one field that says whether the review ran short.
    usage            jsonb,
    partial          boolean,
    lens_failures    integer,
    dollars          numeric,
    seconds          numeric,
    created_at       timestamptz NOT NULL DEFAULT now(),

    -- 🔴 RULE 1, and this single constraint does three jobs (§5.4).
    --
    -- 1. IT CLOSES THE COST ATTACK. `reopened` is subscribed, so a fork pull request's
    --    author can close and reopen their own PR — with no credentials at all, on an
    --    allowlisted customer's repository — and stand up a review loop on our bill.
    --    The same SHA is the same review, and the second insert is refused.
    -- 2. A retried task cannot write a SECOND comment. Comments are never edited and
    --    never deleted any more, so a duplicate is permanent.
    -- 3. A repeated webhook becomes harmless.
    --
    -- ALL FOUR COLUMNS, and `head_sha` is the one that is easy to drop. Without it the
    -- key says "one review per pull request" and a new push — a genuinely different
    -- revision — is refused as a duplicate, which is the opposite failure and a silent
    -- one: the customer sees no review and no error.
    --
    -- (2026-10-05: the key gained a fifth column, `upgrade`, for the review a command buys of a commit
    -- under a row of its own — see the end of this file. For every review that is a head's own, the four
    -- columns below are still the whole of it.)
    CONSTRAINT reviews_one_per_head_sha
        UNIQUE (installation_id, repo, pr, head_sha)
);

-- The daily cap (§5.4, second layer) counts a day's reviews for one installation
-- before any work is queued, so it reads exactly these two columns.
CREATE INDEX IF NOT EXISTS reviews_by_installation_day
    ON reviews (installation_id, created_at);


-- The capture rows: one per finding a review produced, published or not.
--
-- 🔴 IT STORES NO MODEL PROSE. Not `claim`, not `failure_scenario`, not `fix`, not
-- `contradicted_by`, not `evidence` — and the next person here will be adding one of
-- them to make a dashboard read better. Three reasons, and the first two are why the
-- text is not being LOST:
--
-- * The outcome loop does not need it. The verdict join is `repo + pr + published`
--   (§7.3) and matches on `fingerprint`; not one of those columns is prose.
-- * The text is not lost, it is UNDUPLICATED. It lives in the pull request comment on
--   the customer's own repository, which is where the reader reads it.
-- * The box this service runs on also serves a public application. A store of other
--   people's un-triaged security findings, in prose, is the one asset here worth not
--   creating in the first place.
--
-- The quoted evidence survives as `anchor_quote_sha`, a hash, because equality is the
-- whole of what `_same_quotation` and `_same_code` ask of it.
CREATE TABLE IF NOT EXISTS findings (
    -- 🔴 RULE 6: the insertion order, and it is not decoration.
    -- `collect_outcomes.index_by_fingerprint` walks these rows in order and the FIRST
    -- row wins a fingerprint — so the walk order decides which `review_id` a verdict is
    -- filed under. When that order was not stable the same capture file gave different
    -- answers on different runs; it was lived through once as a `PYTHONHASHSEED`
    -- defect. A `bigserial` makes the order a recorded fact rather than a property of
    -- whatever the reader iterated.
    seq                  bigserial PRIMARY KEY,
    -- NULLABLE, because `learn/capture.py` records `fingerprint: None` for a finding
    -- that never anchored: there is no honest cross-run identity for it, and an
    -- invented one attaches one unanchored finding's history to another.
    fingerprint          text,
    -- The FK belongs here and not on `outcomes` below. A capture row is written by the
    -- same worker that wrote its review, so an orphan is a bug rather than a race, and
    -- a capture row naming no review is a record of the wrong thing.
    review_id            text NOT NULL REFERENCES reviews (review_id) ON DELETE CASCADE,
    file                 text,
    line                 integer,
    anchor_end_line      integer,
    anchor_quote_sha     text,
    category             text,
    lens                 text,
    severity             text,
    evidence_class       text,
    -- Rule 3 again: measured, therefore nullable and undefaulted. A confidence of 0.0
    -- is a model saying "certainly not"; an absent confidence is nobody having asked.
    confidence           double precision,
    self_confidence      double precision,
    contributing_lenses  jsonb,
    -- `stage:passed` pairs and no prose, which is what makes an absorbed row
    -- attributable at all: before it existed no artifact could say WHICH gate absorbed
    -- a finding, and `dedup_cluster` and `claim_overlap` were indistinguishable inside
    -- the largest pool in the funnel.
    trace_stages         jsonb,
    published            boolean NOT NULL
);

-- The verdict join is `repo + pr + published` (§7.3) and reaches these rows through
-- `review_id`; the fingerprint index is what a verdict lands on.
CREATE INDEX IF NOT EXISTS findings_by_review ON findings (review_id, seq);
CREATE INDEX IF NOT EXISTS findings_by_fingerprint ON findings (fingerprint);


-- What a human said about a finding.
--
-- 🔴 NO WRITER SHIPS ANY MORE, AND THE TABLE STAYS. The `/fp`, `/wontfix` and `/fixed`
-- grammar left the product on 2026-09-05 — advertised under every finding in five
-- languages and never going to be used — so `records.record_verdict` is gone and the
-- front door queues no `verdict` kind. What is kept is the DATA: the verdicts written
-- between 2026-08-26 and 2026-09-05, which `db.rejoin_outcomes` still
-- repairs on every deploy and `metrics` still counts by `author_association` — its other
-- reader, `tools/ci/collect_outcomes`, retired with `review-pr.yml` on 2026-09-13. Dropping a table
-- to tidy up after a feature is how a measurement corpus disappears; the columns below
-- describe rows that exist, and every rule they carry was paid for by them.
CREATE TABLE IF NOT EXISTS outcomes (
    fingerprint         text NOT NULL,
    outcome             text NOT NULL,
    -- NULLABLE on purpose, and the nullability is what makes the key below subtle: a
    -- `/fixed` carries no written reason and a `/wontfix` is refused without one.
    reason              text,
    -- NO FOREIGN KEY, and this one is the opposite decision from `findings` above. A
    -- verdict can name a review whose row is gone, and an unjoinable verdict names no
    -- review at all — §7.4: "somebody said something somewhere we did not read" is
    -- kept WITH its reason rather than dropped. An FK would delete exactly the
    -- verdicts §7.3 warns about losing, and the panel would read `0 labelled` forever.
    review_id           text,
    -- RECORDED AND FILTERED LATER, never filtered at write time. On a public repository
    -- anyone can type `/fp <id>`, and this project measured TWELVE bad labels closing
    -- its highest-value lens. The field is kept so the filter can be re-run with a
    -- different rule; throwing it away makes that impossible.
    author_association  text,
    --: The id of the comment the verdict came in. See the constraint below.
    source              text,
    created_at          timestamptz NOT NULL DEFAULT now(),

    -- 🔴 RULE 5: FOUR columns, and `created_at` is NOT one of them. Measured: with the
    -- timestamp in the key, one verdict became THREE rows across three pushes, because
    -- the collector re-reads the same reply on every run and each read carried a new
    -- timestamp. The key is what the collector's own dedupe set already keys on
    -- (`fingerprint, outcome, reason, review_id`), so the database and the tool agree
    -- rather than each holding a different idea of identity.
    --
    -- 🔴 `NULLS NOT DISTINCT`, WITHOUT WHICH THE FOUR COLUMNS ARE NOT A KEY AT ALL.
    -- Postgres's default is that a NULL never equals a NULL, so under it two rows with
    -- the same fingerprint, the same outcome and no reason do NOT conflict — and a
    -- `/fixed`, the most common verdict there is, carries no reason. The measured
    -- three-rows-per-verdict failure would come straight back through a clause nobody
    -- can see in a column list. It needs Postgres 15; `db._require_supported` says so
    -- by name.
    -- 🔴 AND THE COMMENT THAT CARRIED IT IS PART OF THE KEY. Without `source` the key is
    -- the VALUE, so two DIFFERENT people writing the same verdict for the same finding
    -- collapse into one row — and this corpus's whole value is that it counts humans.
    -- `author_association` does not separate them: two `OWNER`s produce identical rows.
    -- Nullable, and `NULLS NOT DISTINCT` keeps the old behaviour for a writer with no
    -- comment to name.
    CONSTRAINT outcomes_one_row_per_verdict
        UNIQUE NULLS NOT DISTINCT (fingerprint, outcome, reason, review_id, source)
);

CREATE INDEX IF NOT EXISTS outcomes_by_fingerprint ON outcomes (fingerprint);


-- ---------------------------------------------------------------------------------
-- CHANGES TO TABLES THAT ALREADY EXIST
--
-- 🔴 EVERYTHING ABOVE IS `CREATE TABLE IF NOT EXISTS` AND THEREFORE APPLIES NOTHING TO A
-- DATABASE THAT ALREADY HAS THE TABLE. This file's header says so and calls believing
-- otherwise "the silent-no-op class this repository already pays for elsewhere". So a
-- change to an existing table is written HERE, as an explicit statement that is safe to
-- run again — which is the same idempotence `CREATE TABLE IF NOT EXISTS` buys, spelled
-- out rather than assumed. NOT "safe to run on every service start": no service runs
-- this, `diffox-migrate` does, and `db.main` says why that is deliberate.
--
-- The rule for anything added below: it must be a no-op on the second run AND correct on
-- a database created from the section above, because a fresh install runs both halves.
-- ---------------------------------------------------------------------------------

-- `installation_recorded` (added 2026-08-26). A delivery the front door acted on by
-- writing an `installations` row. Dropping and re-adding is how a CHECK is changed, and
-- it uses THE SAME NAME the CREATE TABLE above gives it — a second name would leave a
-- fresh database carrying two equivalent constraints, one of which nobody would think to
-- update next time. On a fresh database this drops the constraint created seconds
-- earlier and puts back an identical one; on an existing database it is the change.
--
-- 🔴 AND ADDED BACK `NOT VALID`, AS EVERY CHECK THIS FILE DROPS AND ADDS AGAIN IS (`test_schema` holds it). A rollback
-- runs the older file's re-add with that release's own list, and a CHECK added without `NOT VALID` scans every row
-- already in the table: one row holding a value the older list lacks and the rollback's schema step fails, which
-- leaves the API and the workers stopped (the box's deploy script). Found on 2026-11-08 on `site_traffic`.
-- `NOT VALID` skips that scan and still refuses every new row outside the list, which is all the older code needs.
-- A guarded add (`DO $$ … EXCEPTION WHEN duplicate_object`) needs none: an older file's meets the constraint already
-- there and leaves it.
ALTER TABLE webhook_deliveries
    DROP CONSTRAINT IF EXISTS webhook_deliveries_state_is_known;
ALTER TABLE webhook_deliveries
    ADD CONSTRAINT webhook_deliveries_state_is_known
    CHECK (state IN (
        'received', 'pending', 'forged', 'bot_loop', 'not_allowed', 'no_key',
        'unknown_installation', 'installation_recorded', 'merge_recorded', 'capped',
        'no_trigger', 'outsider',
        'duplicate', 'db_timeout', 'db_unavailable', 'replay', 'claimed', 'done',
        'failed'
    )) NOT VALID;


-- `reviews.merged_at` / `reviews.closed_at` (added 2026-09-03). When the pull request a
-- review was written for was closed, and merged if it was — stamped by the front door
-- from the `pull_request.closed` delivery (`webhook._record_merge`). Rule 3: NULL is
-- "still open, or closed before these columns existed", never a merge that did not
-- happen; `closed_at` is set on every close, merged or not, so "closed without merging"
-- is `closed_at IS NOT NULL AND merged_at IS NULL`. Both are GitHub's own timestamps.
-- What they buy is in `metrics.totals`: time to merge, and the count of reviews that
-- finished AFTER the merge — the number that says whether a review was fast enough to
-- matter, which every dashboard in the market quotes and no comment on a pull request
-- can say about itself.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS merged_at timestamptz;
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS closed_at timestamptz;

-- `findings.at_merge` / `at_merge_checked_at` (added 2026-09-03). Whether the lines a
-- finding pointed at CHANGED between the head the review read and the merge commit —
-- `service/merged.py` writes it once the pull request merges, for every anchored
-- finding, shown or held back, from the code and not from a human typing a command.
-- Rule 3: NULL is "nobody has looked"; the four values are that module's vocabulary and
-- the CHECK is what refuses a fifth. The quoted lines are still not stored: the check
-- reads the two versions from GitHub and keeps only the answer.
-- `findings.fix_offered` / `fix_refused` (added 2026-09-03). Whether this finding was
-- offered a one-click suggestion, and — when it was not — the sentence that says why.
--
-- 🔴 THE REASONS EXISTED AND WERE THROWN AWAY. `synth.eligible` and `gate.check` both
-- answer in sentences, `Patch.refused` carries them per finding, and `suggestions_for`
-- counted them into `refused` and dropped the text. So "why did THIS finding get no
-- button" could not be answered from the record at all — the operator had to guess, which
-- is the defect class this schema argues about everywhere else.
--
-- THREE STATES, AND `NULL` IS THE THIRD: nobody asked. A finding that was never published
-- or never placed inline is not a refusal, and reading its absence as one would put a
-- judgement in the record where a silence belongs.
-- `installations.quiet_agents` / `agent_tally` and `findings.held_by` (added 2026-09-04).
-- THE DIAL LEFT ON 2026-11-06 AND ITS TWO COLUMNS WAIT FOR THEIR DROP (the note beside `summary_mode` below says
-- when); `held_by` stays, for the holds that remain. What follows is why the dial was built.
-- The per-installation dial, in the grain the measurement chose: AGENTS, not a threshold.
-- in the strictness dial's priced measurement — the budget is a no-op in both
-- directions, a confidence cut drops true and false findings in the same proportion, and
-- precision of the published set runs from 0.12 to 0.78 BY AGENT and flips with the code
-- under review. So what an installation's own 👍/👎 can say is "this agent is noise on
-- our code", and that is what is stored.
-- NARROWED, NOT OVERTURNED (2026-10-08): that measurement cut on the finder's CONFIDENCE. The selector's probability
-- is the threshold an installation sets (`installations.sensitivity` below; the design is
-- in the sensitivity and turned-down agents design), and these agent columns stay the
-- dial that learns from the installation's own reactions.
--
-- `agent_tally`: `{agent: {"up": n, "down": n}}`, recomputed from `findings.reaction_*` by
-- `records.refresh_agent_standing` — a derived view kept as a column so the console can
-- show it without the aggregate, and NULL until the first refresh.
-- `quiet_agents`: `[{"agent", "by", "at"}]`, `by` one of `reactions` (the rule) or
-- `customer` (the switch in Settings); a customer's entry is never moved by the rule.
-- `findings.held_by`: `quiet:<agent>` on a finding the engine published and this service
-- held back for that installation — `declined` and `stood_down` for the holds that came after
-- (`records.DECLINED`, `records.STOOD_DOWN`) — NULL for every finding that reached the pull request.
-- The engine's `published` is untouched: it says what the review found; this says what
-- the customer asked not to see, and the two must stay separable.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS quiet_agents jsonb;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS agent_tally jsonb;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS held_by text;

ALTER TABLE findings ADD COLUMN IF NOT EXISTS fix_offered boolean;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS fix_refused text;
ALTER TABLE findings DROP CONSTRAINT IF EXISTS findings_fix_reason_iff_refused;
ALTER TABLE findings ADD CONSTRAINT findings_fix_reason_iff_refused
    CHECK (fix_offered IS NOT FALSE OR fix_refused IS NOT NULL) NOT VALID;

ALTER TABLE findings ADD COLUMN IF NOT EXISTS at_merge text;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS at_merge_checked_at timestamptz;
ALTER TABLE findings DROP CONSTRAINT IF EXISTS findings_at_merge_is_known;
ALTER TABLE findings ADD CONSTRAINT findings_at_merge_is_known
    CHECK (at_merge IS NULL OR at_merge IN ('changed', 'unchanged', 'file_gone', 'unreadable')) NOT VALID;

-- `installations.greeted_at` (added 2026-09-03). When the one "installed, not started"
-- comment was posted on a pending installation's first pull request — or, when the
-- installation was admitted before a worker got to it, when that was noticed. NULL is
-- "never spoken to"; the front door queues a `greet` row only while it is NULL, and the
-- row's id (`greet:<installation id>`) is the second guard. One greeting per
-- installation, ever.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS greeted_at timestamptz;

-- Who clicked "Install", and what the admission gate made of them (added 2026-09-13).
-- `sender_id`/`sender_login`: the GitHub USER who installed — for an organisation the
-- admin who did it, for a personal account the account itself. The signup credit is
-- keyed on this as well as on the account (`records.grant_signup_credit`), because an
-- organisation is free and unlimited and a person is not. `sender_created_at`: that
-- user's GitHub account age, fetched by the `admit` job; NULL until it ran.
-- `gate_verdict`/`gate_at`: what the automatic gate decided and when. NULL is "the gate
-- never ran" — closed beta, or a lookup that failed — which has to stay separable from
-- "the gate held this installation", or a dead gate reads as a strict one.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS sender_id bigint;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS sender_login text;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS sender_created_at timestamptz;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS gate_verdict text;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS gate_at timestamptz;

-- `internal_at` (added 2026-09-21): an operator counted this ACCOUNT as internal on Growth, and
-- when. NULL is a customer. `records.mark_internal` writes every installation of the account at
-- once and Growth reads "any row of the account", so a reinstall needs no carry in
-- `remember_installation`: the new row is already the account's. A moment and not a flag, this
-- file's own rule — `uninstalled_at` says why.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS internal_at timestamptz;


-- `outcomes.source` (added 2026-08-26). A verdict is idempotent on the COMMENT that
-- carried it, not on its value: two different people writing the same verdict for one
-- finding are two labels, and the old unique discarded the second silently. The column is
-- added and the constraint replaced; both statements are safe to run again.
ALTER TABLE outcomes ADD COLUMN IF NOT EXISTS source text;
ALTER TABLE outcomes
    DROP CONSTRAINT IF EXISTS outcomes_one_row_per_verdict;
ALTER TABLE outcomes
    ADD CONSTRAINT outcomes_one_row_per_verdict
    UNIQUE NULLS NOT DISTINCT (fingerprint, outcome, reason, review_id, source);


-- `outcomes.typed_id`, and `outcomes.fingerprint` becomes NULLABLE (added 2026-08-27).
--
-- 🔴 MEASURED IN PRODUCTION: the outcomes and the findings joined on NONE of their rows.
-- Not "a few were dropped" — no verdict this service has ever recorded could be attached
-- to the finding it judged. The comment surface prints `fingerprint.SHORT`, which is SIX
-- characters ("short enough to copy"), and the engine keys a finding on TWELVE. The
-- hosted worker wrote down what the human typed and called it the fingerprint, so the two
-- halves of one join held two different widths of one hash and nothing ever compared
-- them. CLAUDE.md names this exactly: a gate and the value it selects must search the
-- same set.
--
-- The rule was already written and already used — `collect_outcomes` resolves a typed
-- prefix against the review's own findings and REFUSES unless exactly one matches
-- ("never guessed", `fingerprint.py`). The hosted path simply never called it.
--
-- So `fingerprint` now holds the RESOLVED twelve on both paths, and `typed_id` keeps what
-- the human actually wrote. `fingerprint IS NULL` is the honest record of "nothing here
-- matched", which `NOT NULL` could express only by refusing to write the row at all — and
-- §7.4's argument against a foreign key is the same argument: somebody said something we
-- could not join, and that is kept WITH its reason rather than dropped.
ALTER TABLE outcomes ADD COLUMN IF NOT EXISTS typed_id text;
ALTER TABLE outcomes ALTER COLUMN fingerprint DROP NOT NULL;


-- `typed_id` JOINS THE KEY (added 2026-08-27), and without it the fix above quietly undid
-- the fix before it.
--
-- 🔴 `outcomes.source` exists because two people writing the same verdict are two labels
-- and the old key collapsed them — "this corpus's whole value is that it counts humans".
-- A verdict that resolves to no finding now stores `fingerprint = NULL`, and under
-- `NULLS NOT DISTINCT` two unresolvable verdicts in ONE comment are
--
--     (NULL, 'already_fixed', NULL, NULL, '<the same comment id>')
--
-- twice. Identical, so `ON CONFLICT DO NOTHING` keeps one and the second human judgement
-- is gone: the same collapse, reached through the column added to prevent it.
--
-- NOT HYPOTHETICAL. Production holds five legacy rows whose six-character fingerprints are
-- the only thing keeping them distinct — THREE of them share one comment id, one outcome
-- and one null reason. "Tidying" those five into the new NULL shape would have destroyed
-- two of them, which is how this was found.
--
-- Adding `typed_id` changes nothing for a resolved row (it is a prefix of the fingerprint
-- that is already in the key) and is the only thing separating two unresolved ones. It
-- does not weaken idempotency: re-delivering an edited comment carries the same typed
-- ids, so it still collides and still counts once.
ALTER TABLE outcomes
    DROP CONSTRAINT IF EXISTS outcomes_one_row_per_verdict;
ALTER TABLE outcomes
    ADD CONSTRAINT outcomes_one_row_per_verdict
    UNIQUE NULLS NOT DISTINCT
        (fingerprint, outcome, reason, review_id, source, typed_id);


-- `reviews.completed` (added 2026-08-28). RAN and PRICED are two facts and this schema
-- had one column for both.
--
-- 🔴 `records.unmeasured()` returns `{"funnel": {...}, "partial": True}` and NO `dollars`
-- key, so `complete()` — which writes only the keys it is given — leaves the column NULL
-- for a review that RAN and whose usage could not be read. Two readers then take
-- `dollars IS NOT NULL` to mean "this ran": `already_paid_for`, which is what stops a
-- finished review being paid for twice, and `reviewed_heads`, which picks the incremental
-- base and feeds the auto-pause. Both answer "it never ran" about a review that did.
--
-- The record that DOES say it ran is `funnel` — and it has no readers at all
-- (`grep -rn funnel src/diffox/service/*.py | grep -i select` → nothing). Worse, it
-- cannot be one: measured on production, not one review that carries `funnel` carries a
-- `ran` key, because only `unmeasured()` writes that word. The engine's own funnel is
-- `{"published": 1, "after_corridor": 1, …}`.
--
-- So the fact gets a column of its own instead of being inferred from a price.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS completed boolean NOT NULL DEFAULT false;

-- The backfill INVENTS NOTHING: `dollars IS NOT NULL` is exactly what both readers used
-- to mean by "ran", so copying it forward preserves today's answers precisely. The rows
-- with no price stay `false` — for those we genuinely cannot tell now, and guessing is
-- what this column exists to stop. Idempotent by its own `WHERE`.
UPDATE reviews SET completed = true WHERE dollars IS NOT NULL AND NOT completed;


-- THE PRICE, BESIDE THE COST. `dollars` is what the models charged us and stays that;
-- `charged_usd` is what the customer pays, derived by `diffox.pricing`; `price_version`
-- names the book that did it (`"2026-09/normal"`). Both NULL on every row completed
-- before the book existed — those were charged at cost, and the ledger line beside them
-- says so — and NEVER backfilled: a price computed after the fact under a book the
-- customer was not told about is exactly the surprise the product promises not to send.
--
-- PRIVATE MODE WAS REMOVED 2026-09-12 and this column is NOT touched by that removal: a
-- row written under the private book (`"2026-09/private"`, `"2026-09b/private"`, and
-- their `/unmeasured` forms) keeps its tag and its recorded charge forever.
-- `pricing.book_from_tag` answers `None` for a tag of that shape rather than raising, so
-- the row still renders with the charge it was actually billed — it is simply not one
-- this system can produce again.
-- Nullable with no default for the reason the whole table gives: absent is not zero.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS charged_usd numeric;
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS price_version text;


-- `engine_runs` (added 2026-08-28). WHAT WAS SPENT, one row per invocation.
--
-- 🔴 THE DAILY CAP COUNTED ROWS IN `reviews`, AND A RE-REVIEW CREATES NONE. The worker
-- writes that row with `ON CONFLICT DO NOTHING`, so a second `@diffox-ai` mention on a head
-- already reviewed pays the model in full and the counter does not move. Anyone who can
-- comment on an allowlisted repository could therefore spend without limit, which is the
-- one fence the invited beta needs before it reaches a stranger's repository.
--
-- THE ROW IS WRITTEN BEFORE THE ENGINE IS INVOKED, not after it finishes: the money is
-- spent at the invocation, and a run that crashes afterwards has still been paid for.
-- It survives a failed delivery — `worker._once` SETTLES the row on any exception rather
-- than rolling back (`queue.release` commits), so what was written before the failure
-- stays written. That is the property that makes counting here honest, and it is the
-- reason this is a table rather than a counter on `reviews`: the reviews row is keyed on
-- the head and says nothing about how many times that head was paid for, or on which day.
CREATE TABLE IF NOT EXISTS engine_runs (
    review_id        text NOT NULL,
    installation_id  bigint NOT NULL,
    at               timestamptz NOT NULL DEFAULT now()
);

-- The cap's only query: one installation, one day.
CREATE INDEX IF NOT EXISTS engine_runs_by_day ON engine_runs (installation_id, at);

-- The backfill is DELIBERATELY ABSENT, and saying so is the point: nothing on disk
-- records when a past review was invoked as opposed to created, so a row invented here
-- would be a measurement nobody made. The cap starts counting from the day this ships.

-- `engine_runs.delivery_id` (added 2026-09-08). WHICH DELIVERY SPENT THE MONEY.
--
-- 🔴 THE PAYMENT RECORD COULD NOT SAY WHOSE PAYMENT IT WAS, AND A REFUND HAS TO KNOW.
-- `already_paid_for` is keyed on `review_id`, and `remember_review` upserts on the HEAD,
-- so every delivery that ever touched this head reads the same row: a SECOND delivery on
-- a head an earlier one published and was rightly charged for reads that payment as its
-- own. Refunding on that answer gave back $0.49 of a review that had already posted its
-- comment. The gates that refuse a paid retry — the pull request's ceiling, an empty
-- balance — were therefore held behind an ATTEMPT NUMBER, which is a proxy and not an
-- answer: set high enough to protect the other delivery, it loses our own delivery's
-- refund on attempt 2, and that money is live. This column is what makes the question
-- answerable, and `records.delivery_already_paid` is what asks it.
--
-- NULLABLE, AND NULL IS "NOBODY KNOWS" AND NEVER "MINE". Every row written before this
-- column carries NULL, and nothing on disk says which delivery invoked those runs — the
-- same reason `engine_runs` itself refused a backfill, one column down. An unattributable
-- payment is NOT refunded, because the other reading is the $0.49 defect with a different
-- query. Absent is not a value, which is this repository's rule about every measurement it
-- stores.
--
-- ⚠️ THAT IS NOT THE SAME AS "NOTHING CHANGES FOR A LEGACY ROW", and the first version of
-- this comment claimed it was. The ceiling arm used to refund a head-scoped payment at
-- `attempts > 2`, so a review charged before this column and retried into the ceiling WAS
-- given back; asking about the delivery answers `False` on a NULL row and it is not. The
-- window is a delivery still retrying across the one deploy that adds the column, and
-- `test_a_paid_review_refused_by_a_gate_is_refunded.py` pins the new answer
-- so the difference is a decision.
--
-- ADDITIVE AND IDEMPOTENT, so it cannot fail on the rows already there: no default, no
-- NOT NULL, no CHECK, so there is nothing to validate and no table rewrite, and
-- `IF NOT EXISTS` makes the second run a no-op.
--
-- 🔴 THE CODE STILL NEEDS THE COLUMN, AND SAYING OTHERWISE WAS WRONG. Both the INSERT in
-- `record_engine_run` and the SELECT in `delivery_already_paid` NAME `delivery_id`, so on
-- a database that has not been migrated they raise `UndefinedColumn` rather than falling
-- back to anything. What makes that safe is ORDER and not tolerance:
-- the box's deploy script runs `diffox-migrate` BEFORE it restarts a unit, so the
-- processes serving old code keep serving it until the column exists. The error is
-- deliberately not caught — a swallowed missing column is a review that silently stops
-- recording what it spent.
ALTER TABLE engine_runs ADD COLUMN IF NOT EXISTS delivery_id text;

-- `comment_id`, `reaction_up`, `reaction_down` on `reviews` (added 2026-08-28). The
-- summary comment now ENDS with `x.feedback` — "React with 👍 or 👎 — we read it" — and
-- on the Actions path `tools/ci/collect_outcomes` was what read it, until it retired with
-- `review-pr.yml` on 2026-09-13; `service/thumbs.py` reads it now. The hosted worker
-- runs from a wheel that directory is not in, so without these columns this service was
-- printing a promise it had no way to keep: `comment.post_review` returns the id and
-- `handler` threw it away, and nothing could name the comment to ask GitHub about later.
--
-- 🔴 THREE COLUMNS AND ALL NULLABLE, because the states a reader acts on differently are
-- not two:
--
--   comment_id NULL                      -- nothing was posted, or a review predating this
--   comment_id set, reaction_* NULL      -- posted, and nobody has looked yet
--   comment_id set, reaction_* integer   -- looked, and this is what was there (0 included)
--
-- Collapsing the last two by defaulting the counts to 0 would write "nobody reacted" for
-- every review the scan has not reached — the absent-key-as-value defect, in the one
-- field that exists to say whether the ask was answered.
--
-- NOT on `engine_runs` and not a table of its own: a reaction belongs to the COMMENT, one
-- comment belongs to one review row, and a second table would need a join to answer the
-- only question anyone asks of it.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS comment_id bigint;

-- 🔴 `NULL` MEANS NOT METERED, AND THAT IS THE WHOLE SAFETY PROPERTY OF THIS COLUMN.
-- The product meters: a customer loads USD and spends what they have. But this arrives on
-- a live table with a running installation on it, and a `0` default would stop every
-- review the moment the migration ran. `NULL` keeps today's behaviour exactly — the daily
-- cap still applies — and metering becomes something an operator turns ON by putting a
-- number in. Absent is not zero, which is this repository's rule about every measurement
-- it stores.
--
-- `numeric` AND NOT `double precision`: this is money. A review costs $0.4823 and a
-- balance is a sum of them; binary floating point is not what you add prices with.
-- 🔴 A LEDGER AND NOT A COLUMN, AND THE FIRST DRAFT WAS A COLUMN. `complete` debits in
-- the same transaction as the row that says the review ran — which is right — but it
-- DOES NOT COMMIT, so an `UPDATE installations` there held that row's lock for the whole
-- delivery. The front door writes the same row on every delivery (`remember_installation`)
-- under a five-second statement timeout, so a review completing while a delivery arrived
-- for the same installation would have blocked the front door into a 503, which teaches
-- GitHub the delivery failed. Found by the test suite deadlocking on
-- `DELETE FROM installations WHERE installation_id = 7`.
--
-- Append-only rows contend with nothing, and money wants a ledger anyway: a customer who
-- loads USD is owed an answer to "where did it go", which a single mutable number cannot
-- give. The balance is a SUM.
CREATE TABLE IF NOT EXISTS balance_events (
    seq              bigserial PRIMARY KEY,
    installation_id  bigint NOT NULL,
    -- POSITIVE credits, NEGATIVE charges. One column and not two, so a balance is one
    -- `sum()` and no branch can disagree with the other about the sign.
    amount_usd       numeric NOT NULL,
    -- What happened, in the one word a customer reads beside the number. NO CHECK, so the
    -- set is whatever the writers in `records.py` store, and it is NOT LISTED HERE: this
    -- line named `credit` | `review` long after the writers stored more, and a list in a
    -- comment is the copy nobody updates. `test_billing_is_one_errand.py`
    -- runs every real writer, and `console_billing._movement` words each kind it meets.
    kind             text NOT NULL,
    -- The review a charge belongs to, or NULL for a credit. Not a foreign key: a review
    -- row can be reaped and a charge must not vanish with it.
    review_id        text,
    at               timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS balance_by_installation
    ON balance_events (installation_id, seq DESC);

-- The customer's sign-in (customer-panel spec 2026-09-02 §3; identity spec §4).
-- 🔴 THE TOKEN IS HERE AND NOT IN THE COOKIE. A cookie carries only the opaque id, and
-- the id is stored HASHED (sha256), so a copy of this table cannot be replayed as a
-- session either. Expired rows are deleted when read and by `sweep_sessions`.
CREATE TABLE IF NOT EXISTS user_sessions (
    token_id_hash    text PRIMARY KEY,
    github_user_id   bigint NOT NULL,
    login            text NOT NULL,
    token            text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    expires_at       timestamptz NOT NULL
);

-- One row per Paddle transaction, keyed by Paddle's id: a replayed
-- `transaction.completed` finds its row and credits nothing twice (spec §2 idempotency).
-- `installation_id` is nullable because an `orphan` payment — Paddle told us about a
-- transaction whose custom_data names no installation we know — must still be recorded.
CREATE TABLE IF NOT EXISTS payments (
    transaction_id   text PRIMARY KEY,
    installation_id  bigint,
    github_user_id   bigint,
    login            text,
    amount_usd       numeric NOT NULL,
    currency         text NOT NULL,
    status           text NOT NULL
        CONSTRAINT payments_status_is_one_of_the_five
        CHECK (status IN ('created', 'completed', 'credited', 'refused', 'orphan')),
    created_at       timestamptz NOT NULL DEFAULT now(),
    completed_at     timestamptz,
    raw              jsonb
);
CREATE INDEX IF NOT EXISTS payments_by_installation
    ON payments (installation_id, created_at DESC);

-- What a credit refers to: the Paddle transaction for a `top_up`. NULL for the
-- operator's hand-written `credit` and for a `review` charge (which names `review_id`).
ALTER TABLE balance_events ADD COLUMN IF NOT EXISTS reference text;

-- 🔴 ONE CHARGE PER REVIEW, ENFORCED HERE. `complete` can be reached twice for one review
-- — a delivery released back to `pending` and re-claimed — and a customer charged twice
-- for one review would be the worst defect this table can have.
--
-- AND ONE REFUND (2026-09-06). The retry guard gives a charge back when a review ran and
-- could not be published — the opposite line, `kind = 'refund'`, under the same review id,
-- so the ledger still names the pull request. The index is therefore on (review_id, kind):
-- one charge, one refund, never two of either. `one_charge_per_review` was the
-- single-column version and is dropped BY NAME so a database bootstrapped before this
-- change lands here too; on the second run both statements are no-ops.
DROP INDEX IF EXISTS one_charge_per_review;
CREATE UNIQUE INDEX IF NOT EXISTS one_charge_per_review_and_kind
    ON balance_events (review_id, kind) WHERE review_id IS NOT NULL;

ALTER TABLE reviews ADD COLUMN IF NOT EXISTS reaction_up integer;
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS reaction_down integer;

-- The scan's only query: the reviews that have a comment and no reading yet, newest
-- first. Partial, because the rows it must never return are the overwhelming majority
-- once the scan has run — and a partial index states that intent where a reader will
-- meet it rather than in the query alone.
CREATE INDEX IF NOT EXISTS reviews_awaiting_reaction
    ON reviews (created_at DESC)
    WHERE comment_id IS NOT NULL AND reaction_up IS NULL;

-- `comment_id`, `reaction_up`, `reaction_down` on `findings` (added 2026-08-29). The
-- SAME three columns as on `reviews` above, one level down, and the reason they are not
-- the same columns is that they answer different questions: a thumb on the summary says
-- "this review was worth reading", a thumb on an inline comment says "THIS FINDING was
-- right". Only the second one can be joined to a lens, a severity or a confidence.
--
-- 🔴 THIS WAS "STRUCTURALLY IMPOSSIBLE" UNTIL 2026-08-29, AND THE STRUCTURE WAS OURS.
-- A reaction belongs to a COMMENT — that is GitHub's, and not negotiable. One comment
-- per review carrying N findings was OUR choice, and it is what made a per-finding
-- reaction unaskable: there was no comment to count it against. The plan listed this
-- under "won't do (structurally impossible)" for exactly that reason. Inline comments
-- removed the structure, not the platform.
--
-- WHY IT IS WORTH A MIGRATION: signal is this project's measured bottleneck — in
-- production, typed verdicts came to under a tenth of the published findings, and from
-- one repository and one person. A verdict costs somebody a sentence; a reaction costs a click, and it is
-- the only cheap signal that scales with the number of FINDINGS rather than with the
-- reader's willingness to write.
--
-- The three states are the ones `reviews` documents above, and they are nullable for the
-- same reason. What is added here is a fourth that belongs to this table alone:
--
--   comment_id NULL                      -- this finding was never placed inline, and
--                                        -- there is nothing to ask about. NOT "nobody
--                                        -- reacted": most findings in the record
--                                        -- predate inline comments entirely.
ALTER TABLE findings ADD COLUMN IF NOT EXISTS comment_id bigint;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS reaction_up integer;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS reaction_down integer;

-- 🔴 THE ONE EXCEPTION TO "NO PROSE", AND IT IS A DECISION. A
-- finding the gate held back is listed under the review with its reason, and the operator
-- asked for a way to publish one after the fact — "kullanıcı seçsin". Publishing needs
-- the sentence, and the sentence was nowhere: the clone is deleted when the review ends
-- and every column above is a fact about the finding, not its words. So the three
-- fields a finding is made of are kept HERE, for HELD findings only, for thirty days
-- (`records.HELD_TEXT_DAYS`, purged by the reconcile timer) and wiped the moment one is
-- published — the pull request has it from then on. A published finding stores nothing;
-- its text is on GitHub. The privacy page said exactly this until a change cut
-- every legal page to its short form, which names no span; the console is what states the
-- thirty days to the customer now (a review's "Kept text" box, the overview, the floor's help).
ALTER TABLE findings ADD COLUMN IF NOT EXISTS claim text;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS failure_scenario text;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS fix text;

-- THE HELD SET, AS AN INDEX: the rows the three columns above are kept for. The Findings
-- page counts this set once per chip — a decision `console.py` records rather than a
-- GROUP BY that could drift from the chip's own filter — and without this each count read
-- every row of `findings`, every installation's. It stays small by construction:
-- `forget_held_text` wipes `claim` after `HELD_TEXT_DAYS` and publishing clears the held
-- state, so a row leaves the index the day it stops being held. `severity` and `lens` ride
-- along because they are what the chips filter on, which lets a count finish inside the
-- index. 🔴 THE WHERE BELOW IS THE HELD PREDICATE AND MUST STAY PROVABLY IMPLIED BY IT —
-- `records._held_where` and `records.HELD_FINDING_WHERE`; a rewording the planner cannot
-- prove (a `coalesce`, an `IS NOT TRUE`) silently stops this serving them.
-- `test_the_held_counts_are_served_by_their_own_index.py` is what notices,
-- and its header carries the measurement that bought this and the mutations it was run against.
CREATE INDEX IF NOT EXISTS findings_held_with_text
    ON findings (review_id) INCLUDE (severity, lens)
    WHERE NOT published AND claim IS NOT NULL;

-- 🔴 THE ID SPACES ARE DIFFERENT AND THE COLUMN NAME CANNOT SAY SO. `reviews.comment_id`
-- is an ISSUE comment (`/issues/comments/{id}`); this one is a PULL REVIEW comment
-- (`/pulls/comments/{id}`). They are separate resources with separate id spaces, and an
-- id from one passed to the other's path answers 404 — which a scan would record as
-- "unreadable" forever, on every row, with nothing able to say why. `thumbs.read_one`'s
-- docstring has warned about this since it was written; the columns are where a reader
-- meets the warning.

-- The scan's only query. `seq` DESC rather than a timestamp because `findings` has no
-- `created_at` — the bigserial IS the insertion order, and rule 6 at the top of this
-- table says that order is a recorded fact rather than an accident.
CREATE INDEX IF NOT EXISTS findings_awaiting_reaction
    ON findings (seq DESC)
    WHERE comment_id IS NOT NULL AND reaction_up IS NULL;



-- A CEILING THIS INSTALLATION CHOSE, or NULL to follow the deployment's.
--
-- `Settings.daily_review_cap` is one number for every installation at once — the panel
-- printed "cap 50/installation", which is true about how it is APPLIED and false about
-- how it is SET. These two columns are where a customer's own plan is written.
--
-- NULLABLE FOR THE REASON `lang` IS, and the same third state: NULL is "has not chosen"
-- and falls back to the deployment default, which is a different fact from "chose 50".
-- Storing the default here instead would freeze today's number into every row and make
-- a change to the deployment default silently not apply to anybody.
--
-- 🔴 ZERO IS REFUSED, AND NOT BECAUSE IT IS MEANINGLESS. `0` would read as "never review
-- this installation" — which `status = 'blocked'` already says, and a second way to say
-- one thing is a second authority that drifts from the first. The CHECK sends the
-- operator to the column that owns that answer.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS daily_review_cap integer;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS weekly_review_cap integer;
DO $$ BEGIN
    ALTER TABLE installations ADD CONSTRAINT installations_caps_are_positive
        CHECK ((daily_review_cap IS NULL OR daily_review_cap > 0)
           AND (weekly_review_cap IS NULL OR weekly_review_cap > 0));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- HOW MANY COMMITS OF ONE PULL REQUEST ARE REVIEWED AUTOMATICALLY, or NULL to follow the
-- deployment's number (`records.AUTO_PAUSE_AFTER_REVIEWED_COMMITS`).
--
-- The ceiling itself is older than the column: a branch pushed forty times drew five
-- reviews and stopped, for every installation at once. What a customer could not do was
-- say four, or twenty, or none — and the number that bounds their bill was the one thing
-- they had no dial for.
--
-- 🔴 AND ZERO IS ALLOWED HERE, WHERE THE DAILY CAP REFUSES IT. The asymmetry is the
-- whole design and not an oversight: a daily ceiling of zero says "never review this
-- installation", which `status` already says and owns. A per-pull-request ceiling of
-- zero says something `status` cannot — review nothing on your own, and review when I
-- ASK — because the mention path is not paused by this ceiling and never was. So `0` is
-- a customer keeping the product with the automatic half switched off, and the CHECK
-- below is `>= 0` rather than `> 0` for exactly that one value.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS pr_review_cap integer;
DO $$ BEGIN
    ALTER TABLE installations ADD CONSTRAINT installations_pr_cap_is_not_negative
        CHECK (pr_review_cap IS NULL OR pr_review_cap >= 0);
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- THE INSTALLATION'S PUBLISHING FLOOR (2026-09-21), or NULL for everything. 'blocking' holds
-- every finding that is not blocking back as a held finding the customer can still publish —
-- the ENGINE holds it (`calibrate/publish_floor.py`), so it is kept, listed and publishable
-- like any other held finding. NULL for the reason `lang` is: "has not chosen" is a fact of
-- its own. The CHECK is the list of floors, so an unknown value is refused here rather than
-- read as one downstream. Measured as a volume knob, not a quality knob:
-- the severity floor's priced measurement.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS publish_floor text;
DO $$ BEGIN
    ALTER TABLE installations ADD CONSTRAINT installations_publish_floor_is_known
        CHECK (publish_floor IS NULL OR publish_floor = 'blocking');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- THE INSTALLATION'S DEFAULT PRODUCT (2026-10-05), or NULL for the box's own — diffox. 'ultra' asks
-- for diffox ultra on every pull request of this installation (`service/products.choose` says what
-- overrules it, and what happens on a box that is not serving ultra). NULL for the reason `lang` is:
-- "has not chosen" is a fact of its own, and it follows whatever the box's default becomes — which
-- is also why 'diffox' is NOT a value here: it would be a second spelling of NULL that every reader
-- had to remember. The CHECK is the list of products an installation can choose
-- (`products.ARM_OF`), so an unknown value is refused here rather than read as one downstream.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS default_product text;
DO $$ BEGIN
    ALTER TABLE installations ADD CONSTRAINT installations_default_product_is_known
        CHECK (default_product IS NULL OR default_product = 'ultra');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- THE INSTALLATION'S CHANGE OVERVIEW (2026-10-13): the one sentence on a pull request's first review that says what
-- the change is, and the small picture under it of the code outside the pull request that reaches it. NULL IS ON —
-- every installation from before this, and every one that turned it back on: the console stores On as NULL and Off
-- as false (`records.update_installation_settings`), so "never touched" and "turned back on" are one row, and
-- 'true' is never written — a second spelling of NULL is the defect `default_product`'s note names. Read by the
-- handler before the engine (`records.change_notes`, `handler._change_notes`): false starts neither the
-- reader-language call nor `diffox touch`, and both records say `turned_off` — the deployment's own switch
-- (`DIFFOX_CHANGE_LINE`) says `off`, so an operator can tell who turned it off. The rest of the review is unchanged.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS change_notes boolean;

-- WHO ELSE MAY OPEN A PERSON'S OWN PAGE (a decision). A person's page in the new console is for
-- whoever manages the account (an organization's owner on GitHub) and for the person themself; a team's lead who is an
-- ordinary member of the organization opened nobody's but their own. These are the GitHub logins the account's owner
-- NAMED BESIDE THEMSELVES, as they typed them: each may open every person's page of this account, and nothing else
-- changes for them (they manage nothing). NULL IS NOBODY, and an emptied list is stored as NULL, never as '{}': one
-- spelling of "nobody was named". Compared as GitHub compares logins, without case, by its one reader
-- (`records.who_may_open_person_pages`, asked by `api_diary`'s gate). Written by `records.update_installation_settings`
-- alone, which refuses anything that is not a login and more than `records.PERSON_PAGE_VIEWERS_MOST` of them.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS person_page_viewers text[];


-- WHO THE DELIVERY BELONGS TO, resolved ONCE by the front door.
--
-- 🔴 NOT RE-DERIVED IN THE QUEUE. `webhook.handle` already reads
-- `_field(payload, "installation", "id")` before it queues a row — three separate places
-- do — so the worker's fairness lock reads this column rather than parsing `body` a
-- second time. Two derivations of one fact are what `CLAUDE.md` names as the defect, and
-- this one would also put a cast that RAISES into the claim's hot path:
-- `convert_from(body, 'UTF8')` errors on bytes that are not valid UTF-8, which would turn
-- a claim that works today into an exception.
--
-- NULLABLE, because a row queued before this column existed has no answer and inventing
-- one would be worse than saying so. `db.backfill_delivery_installation` fills those in
-- once, and `queue.installations_with_pending` never names a NULL row — so one that
-- survives both is reported by `scan_stranded` instead of sitting invisibly.
ALTER TABLE webhook_deliveries ADD COLUMN IF NOT EXISTS installation_id bigint;

-- THE FAIRNESS QUERY'S INDEX. It groups the CLAIMABLE rows by installation, so the state
-- leads: `webhook_deliveries_claimable (state, received_at)` answers the claim itself and
-- this one answers the grouping the lock walks.
CREATE INDEX IF NOT EXISTS webhook_deliveries_pending_installation
    ON webhook_deliveries (state, installation_id, received_at);

-- 🔴 THE IDEMPOTENCE KEY FOR THE "ADDRESSED" NOTICE, AND IT HAD TO BECOME OURS.
-- `service/addressed` replies in a thread and then resolves it, and its header named the
-- thread's own `isResolved` as the key that stops a second notice. GitHub refuses the
-- mutation for this App — `resolveReviewThread` answers `Resource not accessible by
-- integration`, and another review product prints the same sentence on the same repository, so it is
-- a property of the platform rather than of that module — so the key was never set and
-- every push posted the notice again. Measured over the round of 2026-09-07: 224
-- findings against 211 automatic notices (49% of the review surface), and on one pull request, 39
-- findings against 106 notices with 0 of 43 threads resolved and one thread carrying 11.
--
-- WRITTEN ONLY WHEN THE READER WAS ACTUALLY TOLD — after a reply GitHub gave an id for.
-- A notice recorded but never posted silences that finding for the life of the pull
-- request, which is worse than the repeat this ends.
ALTER TABLE findings ADD COLUMN IF NOT EXISTS addressed_notice_at timestamptz;

-- `installations.privacy` LOST ITS LAST READER on 2026-09-12 (private mode was removed)
-- AND IS NOT DROPPED YET. The documented rollback is `gh workflow run deploy.yml --ref
-- v0.10`, and v0.10 still selects the column at ten sites (`git grep privacy 05ff80f9 --
-- src/diffox/service`): dropping it in the same release that removes its readers turns
-- that rollback into `UndefinedColumn` in `remember_installation`, the console and the
-- panel, and v0.10's own schema cannot put the column back. What moves on a rollback is
-- the code and what does not is the schema, so the DROP lands one release later — once
-- v0.11 is the oldest rollback target. `reviews.price_version` keeps the record of which
-- book priced a review and is NOT touched — a row written under the private book keeps
-- its tag and its charge. `test_findings_are_kept.py` pins the deferral.
--
--   ALTER TABLE installations DROP COLUMN IF EXISTS privacy;   -- after v0.11

-- `installations.summary_mode` LOST ITS LAST READER AND WRITER on 2026-09-21 (the summary
-- setting was removed: nothing ever read it) AND IS NOT DROPPED YET, for the reason above
-- word for word: v0.20 selects it in the console, the panel and `records` (`git grep
-- summary_mode v0.20 -- src/diffox/service`), so dropping it in the release that removes
-- those readers turns the documented rollback into `UndefinedColumn` on every settings
-- page. The DROP lands once the release carrying the removal is the oldest rollback target.
-- `test_findings_are_kept.py` pins the deferral.
--
--   ALTER TABLE installations DROP COLUMN IF EXISTS summary_mode;

-- `installations.quiet_agents`, `agent_tally` and `agent_preferences` LOST THEIR LAST READERS AND WRITERS on 2026-11-06
-- (the agents dial was removed: no live arm runs agents, so nothing it held ever reached a review of today's engines)
-- AND ARE NOT DROPPED YET, for the reason above word for word: v0.127 selects them in `records`, `preferences` and the
-- console (`git grep quiet_agents v0.127 -- src/diffox/service`), so dropping them in the release that removes those
-- readers turns the documented rollback into `UndefinedColumn` on the operator's pages, on an install and in the hourly
-- thumbs timer. The DROP lands once the release carrying the removal is the oldest rollback target.
-- `test_findings_are_kept.py` pins the deferral.
--
--   ALTER TABLE installations DROP COLUMN IF EXISTS quiet_agents;
--   ALTER TABLE installations DROP COLUMN IF EXISTS agent_tally;
--   ALTER TABLE installations DROP COLUMN IF EXISTS agent_preferences;

-- `llm_calls` (added 2026-09-13). ONE ROW PER LLM ATTEMPT, RETRIES INCLUDED.
--
-- 🔴 THE RECORD THAT DID NOT OUTLIVE ITS PROCESS. `OpenRouterClient._record_attempt`
-- and `GeminiClient._attempt_row` already write a row for every attempt — ok, retried,
-- failed alike — and `harness/cli.py:111` reduced them to `by_stage`/`by_provider`/
-- `calls` before anything was stored, so the rows died with the engine. Measured
-- 2026-09-13 over 2,077 stored PR artifacts: 1,308 retries, 312 permanent failures and
-- 3,674 seconds of backoff that production has no column for. Worse, `cli.py:179`
-- exempts `"retried"` beside `"ok"` when it counts `failed`, so the aggregate records a
-- retry as explicitly NOT a failure.
--
-- NULLABLE MEASUREMENTS AND NO `DEFAULT 0`, for `reviews`' Rule 3. A retried attempt is
-- a MEASURED zero — nothing was billed — and a gateway that answered without a price is
-- NOT measured; `cost numeric` NULL keeps them apart and a default would merge them.
-- `provider` is NULL on every Gemini row because that client names none: absent, never
-- "measured and unknown".
--
-- `stage` CARRIES TWO VOCABULARIES ON PURPOSE, and they do not collide. An engine row
-- says where inside `review()` the call happened (`intent`, `lens`, `dedup`,
-- `corridor`); a handler row says which of `Bill.STAGES` bought it (`titles`,
-- `suggestions`, `translation`). Together they are "where in the whole review this call
-- happened", which is one question — the engine's calls are all inside `Bill`'s single
-- `engine` stage, so this column REFINES `usage->'stages'` rather than restating it.
--
-- NO BACKFILL, for `engine_runs.delivery_id`'s reason one screen up: these rows were
-- never written, so every review before this table is a review whose calls nobody knows.
-- An invented row is worse than an absent one.
--
-- 🔴 TWO THINGS THE PANEL WILL GET WRONG, WRITTEN HERE BECAUSE THIS IS WHAT ITS AUTHOR
-- READS FIRST.
--
-- `sum(llm_calls.cost)` IS NOT `reviews.dollars` AND MUST NOT BE PUBLISHED AS IT.
-- Gemini's context-cache STORAGE charge is billed per cache entry over its TTL, not per
-- call (`llm/gemini.py`'s cache ledger), so it attaches to no row here and can never be
-- summed out of this table; `harness/cli.py` publishes `call_dollars` beside `dollars`
-- for exactly this gap and measured it at +26.72% on the shipped arm. Two numbers that
-- differ by a quarter, printed side by side without saying which is which, is the
-- denominator rule broken in one cell.
--
-- `started_at` IS NULL ON EVERY GEMINI ROW, so `WHERE started_at > …` silently drops
-- that vendor and answers a question about OpenRouter while wearing the shape of an
-- answer about everything. `GeminiClient._attempt_row` records `seconds` and no start
-- instant. Window a query through `reviews` (join on `review_id`) and the whole of both
-- vendors is in it.
CREATE TABLE IF NOT EXISTS llm_calls (
    seq           bigserial PRIMARY KEY,
    review_id     text NOT NULL REFERENCES reviews (review_id) ON DELETE CASCADE,
    delivery_id   text,
    -- 🔴 `delivery_id` ALONE CANNOT TELL TWO RUNS APART, WHICH IS WHAT IT WAS ADDED TO
    -- DO. The re-run this service allows is a RETRY OF THE SAME DELIVERY:
    -- `handler.py`'s `delivery.attempts > 2 and already_paid_for` lets attempts 1 and 2
    -- run, and `queue.py`'s `_CLAIM` increments `attempts` on the row while
    -- `delivery_id` — `webhook_deliveries`' own primary key — does not move. `review_id`
    -- is head-scoped and does not move either. So two whole sets of rows landed under
    -- one `(review_id, delivery_id)` with nothing between them, and any reader summing
    -- a review's calls or its dollars counted both runs as one.
    --
    -- NULLABLE AND NO `DEFAULT 0`, rule 3 in the one place it is easiest to break: a row
    -- written before this column existed was made by an attempt nobody recorded, which
    -- is not attempt zero. `0` would file that guess as a measurement, and the whole
    -- table exists because guesses were being filed as measurements.
    delivery_attempt integer,
    stage         text NOT NULL,
    label         text,
    model         text NOT NULL,
    served        text,
    provider      text,
    attempt       integer NOT NULL,
    outcome       text NOT NULL,
    reason        text,
    input_tokens  integer,
    output_tokens integer,
    thoughts      integer,
    cached        integer,
    cost          numeric,
    cost_source   text,
    finish        text,
    seconds       double precision,
    slept         double precision,
    started_at    timestamptz
);
CREATE INDEX IF NOT EXISTS llm_calls_by_review ON llm_calls (review_id);
CREATE INDEX IF NOT EXISTS llm_calls_by_time ON llm_calls (started_at);

-- WHO CHANGED AN INSTALLATION, WHEN, AND TO WHAT. One append-only row per action through
-- the eight routes a person uses to change state: four in the console (publish a held
-- finding, the agents, the settings, a top-up) and four in the panel (status, approve,
-- credit, settings).
--
-- 🔴 EVERY ONE OF THOSE ROUTES ALREADY KNEW WHO, AND THREW IT AWAY. Each computes the
-- caller to AUTHORISE the request and then discards it: `balance_events` has no actor
-- column, `installations` is overwritten in place, and until this table there was no
-- audit record under any name. "Nobody touched it" and "somebody changed it and changed
-- it back" were the same record — this repository's most expensive defect class, in the
-- one place an account's standing and money are decided.
--
-- ONE TABLE AND NOT A COLUMN ON EACH, for three reasons. Two of the eight routes
-- (`publish`, `agents`) change nothing that has a row of its own to carry a `changed_by`.
-- A column records only the LAST change, because the row is overwritten. And
-- `balance_events` already made this argument for money: append-only rows contend with
-- nothing. `seq` is a serial on purpose, as it is there — RULE 2 above forbids a serial
-- where a row must be filed under an identity that comes from outside; an action has
-- none, and each row IS a new event.
--
-- 🔴 A LOG OF CHANGES, NOT OF ATTEMPTS. A save that moves nothing writes no row, on either
-- side: `records.changed` compares before and after, and a repeat of the same value is not
-- an event in an account's history. So two identical saves and one save leave the same
-- table, and that is the contract rather than a gap — "somebody pressed Save and nothing
-- happened" is an access question, answered by the request log, not by this table. The
-- reviewer read the skip as the empty-vs-never-ran defect; it would be, if this
-- recorded requests.
--
-- NO `CHECK` ON `action`, DELIBERATELY. This file is a bootstrap and applies nothing to a
-- table that already exists, so a CHECK listing today's eight verbs could never admit a
-- ninth without a real migration. The vocabulary is refused one layer up instead, by
-- name, in `records.record_action` — the same place `set_status` refuses a status.
CREATE TABLE IF NOT EXISTS actions (
    seq              bigserial PRIMARY KEY,
    at               timestamptz NOT NULL DEFAULT now(),
    -- Two values, and they will never be three: a CHECK here costs nothing to keep.
    actor_kind       text NOT NULL CHECK (actor_kind IN ('customer', 'operator')),
    -- 🔴 NULL ON EXACTLY ONE DOOR, AND THE CONSTRAINTS BELOW SAY WHICH. An operator who
    -- came through the break-glass PASSWORD carries no person — the password is shared —
    -- so their login is NULL and the page says so in words. An operator who came through
    -- the GitHub door IS a person and is recorded as one. A customer is always a person.
    -- The first draft of this design said "the operator cannot be named"; that is true of
    -- one door and false of the other.
    actor_login      text,
    -- The STABLE half of the identity. A GitHub login can be renamed; an audit trail keyed
    -- only on it would hand one person's history to whoever takes the name next.
    actor_github_id  bigint,
    -- NO FOREIGN KEY, the decision `reviews` and `balance_events` make: an action naming an
    -- installation whose row is gone is still an action that happened, and an FK would
    -- delete exactly the record somebody came looking for.
    installation_id  bigint NOT NULL,
    action           text NOT NULL,
    -- The review, finding seq or agent the action names; NULL when it names the
    -- installation itself.
    target           text,
    -- 🔴 NULL MEANS NOT CAPTURED, NEVER `{}`. An empty object is a value that behaves like
    -- an absence, which is the defect class this repository names first. A route that
    -- knows the old value records it; one that does not leaves NULL, and the page reads
    -- that as "before not captured" rather than as "it was empty".
    before           jsonb,
    after            jsonb,
    -- A customer is always a person.
    CONSTRAINT actions_customer_is_named
        CHECK (actor_kind = 'operator' OR actor_login IS NOT NULL),
    -- Half an identity is not representable: a login and its stable id arrive together or
    -- not at all.
    CONSTRAINT actions_identity_is_whole
        CHECK ((actor_login IS NULL) = (actor_github_id IS NULL))
);
CREATE INDEX IF NOT EXISTS actions_by_installation ON actions (installation_id, at DESC);

-- The fuel gauge's own reading (fuel-brake brief), written by the WORKER — the only unit
-- `provider.env` reaches (`diffox-worker@.service`'s own comment: "the front door's unit
-- does not carry a paid credential it never uses") — and read by the fleet page instead
-- of asking OpenRouter itself: `diffox-api` has no `OPENROUTER_API_KEY` to ask it with.
--
-- ONE ROW PER ATTEMPT, APPENDED, the same shape `balance_events`/`actions` already use for
-- exactly this reason (their own comments): an append-only table contends with nothing,
-- and `seq` needs no identity from outside the attempt itself — `ORDER BY seq DESC LIMIT 1`
-- is "the newest", with no second column to agree with it.
--
-- `balance_usd`/`reason` ARE `service.fuel.TankReading`'S OWN TWO HALVES, carried over
-- rather than re-invented — exactly one is set, never both and never neither, the
-- invariant `fuel.py` already asserts and this table does not re-assert. `checked_at` is
-- when the read was ATTEMPTED, NULL only when `reason` is `'no_key'`: `fuel.tank_reader`
-- never attempts one with nothing configured.
CREATE TABLE IF NOT EXISTS tank_readings (
    seq          bigserial PRIMARY KEY,
    balance_usd  numeric,
    reason       text,
    checked_at   timestamptz
);

-- THE SECOND READING OF A THUMB, when the pull request closes (2026-09-21).
--
-- `reviews_awaiting_reaction` and `findings_awaiting_reaction` ask each comment ONCE, at
-- the first hourly tick after it exists, and `thumbs.py` recorded that as a deliberate
-- floor until a measurement said late arrivals were worth a second look. Measured
-- 2026-09-21 on this repository's own comments with GitHub's own timestamps
-- (the reaction-timing measurement of 2026-09-21): a third of the
-- human 👍/👎 arrived after that tick, and none of them were ever read. So a comment read
-- once is asked ONE more time after its pull request closes — the moment the conversation
-- is over, which bounds the cost at one more request per comment.
--
-- NULL is "not read a second time yet", a timestamp is when it was. No default, for the
-- rule-3 reason: a default cannot tell "nobody asked" from "asked, and here is when".
--
-- NO BACKFILL, ON PURPOSE. Every comment read once before this column existed arrives here
-- NULL, so the pass drains that history once. That is the point rather than a cost: those
-- are the rows whose late votes the old floor never read, and reading them once puts a
-- third of the history's votes into the dial. The queues order by `closed_at DESC`, so a
-- pull request that closed this hour is always asked before the backlog, and each tick
-- spends at most its slice.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS reaction_reread_at timestamptz;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS reaction_reread_at timestamptz;

-- The second pass's two queries, partial for the first pass's reason: once it has run, the
-- rows it must never return are nearly all of them. The findings side keys on `seq` and
-- takes the close from `reviews` through the join, the way its first pass takes the repo.
CREATE INDEX IF NOT EXISTS reviews_awaiting_second_reading
    ON reviews (closed_at DESC)
    WHERE comment_id IS NOT NULL AND reaction_up IS NOT NULL
      AND closed_at IS NOT NULL AND reaction_reread_at IS NULL;
CREATE INDEX IF NOT EXISTS findings_awaiting_second_reading
    ON findings (seq DESC)
    WHERE comment_id IS NOT NULL AND reaction_up IS NOT NULL AND reaction_reread_at IS NULL;

-- `body_forgotten_at` on `webhook_deliveries` (added 2026-09-21). WHEN THE BODY STOPPED BEING
-- WHAT GITHUB SENT. Until this column every body stayed whole for as long as the table lived:
-- a pull request's title and description, every comment typed under a finding, the sender's
-- profile, long after the delivery was decided. `records.forget_old_bodies`, on the
-- reconcile timer, now replaces the body of a SETTLED delivery older than
-- `records.BODY_KEPT_DAYS` with the few fields `release_waiting` still asks of it
-- (`records._KEPT_PATHS`), or with JSON `null` when the bytes could never be read as an object.
--
-- NULL is "the bytes GitHub sent", a timestamp is when they were replaced. No default, for
-- the rule-3 reason. So the sentence beside `body` above — what is stored has to be what was
-- signed — holds for every row this column leaves NULL, and a reader can tell which rows
-- those are instead of trusting that no sweep ever ran.
--
-- THE ROW STAYS: `delivery_id` is the replay guard, and `state` with its times is the record
-- that the delivery came and what was decided about it.
ALTER TABLE webhook_deliveries ADD COLUMN IF NOT EXISTS body_forgotten_at timestamptz;

-- The sweep's query, partial for the reason every partial index here gives: once the sweep
-- has caught up, the rows it must never return are nearly all of them.
CREATE INDEX IF NOT EXISTS webhook_deliveries_body_still_whole
    ON webhook_deliveries (received_at)
    WHERE body_forgotten_at IS NULL;


-- TWO REVIEWS OF ONE COMMIT (2026-10-05). `@diffoxai ultra review` on a commit that already carries its
-- review buys another, with diffox ultra (`handler._review_in`; the design's §3). That is a second row for one
-- head, which `reviews_one_per_head_sha` exists to refuse — so the row says what it is and the key learns it:
-- `upgrade` is NULL for a head's own review, which is every row there was before this, and 'ultra' for the
-- review a command bought under a row of its own (`handler._upgrade_for` says when a command's review is
-- one: also where the commit's own review is filed and not published, or not filed at all, and this
-- installation's reviews run as another product — so an 'ultra' row can be a commit's only review).
--
-- WHAT IT IS NOT: the product a review ran as. A head's own review runs as ultra whenever its installation's
-- default is ultra, and its `upgrade` is NULL. Which book priced a row is `price_version`'s second segment, as
-- it always was.
--
-- 🔴 `NULLS NOT DISTINCT`, FOR `outcomes`' REASON AND WITH MORE AT STAKE. A plain `UNIQUE (…, upgrade)` treats
-- two NULLs as different keys, so adding the column to the key that way would have removed "one review per
-- head" from every review there is — the cost attack, the duplicate comment and the repeated webhook the
-- constraint's own comment lists — without one statement failing. Asked of PostgreSQL before this was written
-- (a probe run on 2026-10-05): the default row twice is refused, the
-- four-column INSERT older code runs is refused the same way, one 'ultra' row is admitted and a second refused.
--
-- THE SAME NAME, dropped and re-added, as every changed constraint in this file is. The CHECK is the list of
-- products a command can name (`products.ARM_OF`;
-- `test_a_commit_is_reviewed_again_with_ultra.py` holds the two to each other).
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS upgrade text;
DO $$ BEGIN
    ALTER TABLE reviews ADD CONSTRAINT reviews_upgrade_is_known
        CHECK (upgrade IS NULL OR upgrade = 'ultra');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
ALTER TABLE reviews DROP CONSTRAINT IF EXISTS reviews_one_per_head_sha;
ALTER TABLE reviews ADD CONSTRAINT reviews_one_per_head_sha
    UNIQUE NULLS NOT DISTINCT (installation_id, repo, pr, head_sha, upgrade);

-- THE PROBABILITY THE PUBLISH RULE DECIDED BY (`Finding.selection_p`, 2026-10-08), at full precision, for every finding
-- a selector scored. NULLABLE, NO DEFAULT, for Rule 3's reason (the note on `confidence` above): a probability of 0.0
-- is a score saying "certainly not", an absent one is nobody having asked — a review whose arm runs no selector writes
-- NULL. The gate's sensitivity preview reads it (`metrics.sensitivity_preview`), and the production read's eighth section
-- counts a review that recorded a tier and whose scored findings did not.
ALTER TABLE findings ADD COLUMN IF NOT EXISTS select_p double precision;

-- THE SENSITIVITY AND THE SCORE A REVIEW RAN AT (2026-10-08), from the engine's own funnel (`govern/manifest._funnel`):
-- `sensitivity` is the tier the publish rule applied — 'high' for a review that ran one with no tier set — and
-- `selector` is 'single' or 'union'. NULL IS "NOT RECORDED": a review from before this, or one whose arm runs no
-- selector — never High, which is a position a review ran at. The engine states it because the service cannot know
-- which tier a review could act on. The CHECKs are the engine's lists (`calibrate/sensitivity.TIERS` and `SCORES`;
-- `test_the_sensitivity_is_recorded.py` holds the two to each other).
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS sensitivity text;
DO $$ BEGIN
    ALTER TABLE reviews ADD CONSTRAINT reviews_sensitivity_is_known
        CHECK (sensitivity IS NULL OR sensitivity IN ('high', 'medium', 'low'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS selector text;
DO $$ BEGIN
    ALTER TABLE reviews ADD CONSTRAINT reviews_selector_is_known
        CHECK (selector IS NULL OR selector IN ('single', 'union'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- THE INSTALLATION'S SENSITIVITY (2026-10-08; 'high' stored since 2026-10-23): the position a review runs at
-- (`calibrate/sensitivity.py`). NULL IS "NEVER CHOSE", the arm's own default: High at a selector, the middle level under
-- a units pipeline (`preferences.effective_sensitivity`). A CHOSEN High IS STORED AS 'high'. Until 2026-10-23 it was
-- NULL, which under lite read as the middle level, so a customer who picked the loosest level was answered with the
-- middle one (the finding classes and levels design, decision 6). A NEW installation
-- gets the product's default written explicitly (`products.NEW_INSTALLATION_SENSITIVITY`,
-- `records.remember_installation`), the opposite of the caps' rule above and for the opposite reason: a default that
-- moved later would otherwise change the volume of an existing customer's reviews in silence. How many comments a
-- review posts, never a quality promise. The CHECK is the engine's tiers (`sensitivity.TIERS`;
-- `test_the_sensitivity_is_the_installations.py` holds the two to each other). DROPPED AND ADDED UNDER ITS
-- OLD NAME, so a rolled-back file's guarded ADD meets `duplicate_object` and leaves this wider CHECK, and any 'high', in
-- place.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS sensitivity text;
ALTER TABLE installations DROP CONSTRAINT IF EXISTS installations_sensitivity_is_known;
ALTER TABLE installations ADD CONSTRAINT installations_sensitivity_is_known
    CHECK (sensitivity IS NULL OR sensitivity IN ('high', 'medium', 'low')) NOT VALID;

-- Automatic sensitivity is opt-in. Keep the human's level separately while the
-- effective `sensitivity` is changed by the reaction timer, so disabling auto restores it.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS sensitivity_auto boolean NOT NULL DEFAULT false;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS sensitivity_manual text;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS sensitivity_adapted_at timestamptz;
ALTER TABLE installations DROP CONSTRAINT IF EXISTS installations_manual_sensitivity_is_known;
ALTER TABLE installations ADD CONSTRAINT installations_manual_sensitivity_is_known
    CHECK (sensitivity_manual IS NULL OR sensitivity_manual IN ('high', 'medium', 'low')) NOT VALID;

-- A machine decision is not a human action. Store its evidence with the change;
-- do not invent an operator identity in `actions`. No FK: the history outlives uninstall.
CREATE TABLE IF NOT EXISTS adaptive_sensitivity_changes (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now(),
    installation_id bigint NOT NULL,
    before_level text NOT NULL CHECK (before_level IN ('high', 'medium', 'low')),
    after_level text NOT NULL CHECK (after_level IN ('high', 'medium', 'low')),
    positive_findings integer NOT NULL CHECK (positive_findings >= 0),
    negative_findings integer NOT NULL CHECK (negative_findings >= 0),
    window_days integer NOT NULL CHECK (window_days > 0),
    minimum_findings integer NOT NULL CHECK (minimum_findings > 0),
    policy text NOT NULL
);
CREATE INDEX IF NOT EXISTS adaptive_sensitivity_history
    ON adaptive_sensitivity_changes (installation_id, at DESC);

-- First readings can follow an earlier close when a pull request reopens. Record
-- every successful finding observation so shared comments use their latest feedback.
-- No backfill: legacy first-read times are unknown; adaptive.evidence can still use
-- a recorded reaction_reread_at without inventing when another reading happened.
ALTER TABLE findings ADD COLUMN IF NOT EXISTS reaction_observed_at timestamptz;

-- A transfer destination is a ledger fact, independent of webhook delivery order or balance sign.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS meter_moved_to bigint;

-- Older transfer pairs used the same transaction timestamp and were appended source first.
-- Match only the next transfer for the same account and timestamp, with the opposite amount.
-- installed_at is a transaction-start timestamp, so it cannot order concurrent installations.
WITH pairs AS (
    SELECT e.installation_id AS source, e.amount_usd, row_number() OVER w AS position,
           lead(e.installation_id) OVER w AS destination,
           lead(e.amount_usd) OVER w AS other_amount
    FROM balance_events e JOIN installations i USING (installation_id)
    WHERE e.kind = 'transfer' AND e.reference = 'reinstall' AND i.account_id IS NOT NULL
    WINDOW w AS (PARTITION BY i.account_id, e.at ORDER BY e.seq)
), candidates AS (
    SELECT DISTINCT p.source, p.destination FROM pairs p
    WHERE p.position % 2 = 1 AND p.source <> p.destination AND p.amount_usd = -p.other_amount
), unambiguous AS (
    SELECT source, min(destination) AS destination FROM candidates
    GROUP BY source HAVING count(*) = 1
)
UPDATE installations i SET meter_moved_to = p.destination FROM unambiguous p
WHERE i.installation_id = p.source AND i.meter_moved_to IS NULL;

-- Approved financial notifications may arrive before their completion notification.
CREATE TABLE IF NOT EXISTS payment_adjustments (
    adjustment_id text PRIMARY KEY,
    transaction_id text NOT NULL,
    action text NOT NULL CHECK (action IN ('refund', 'chargeback', 'chargeback_reverse')),
    amount_usd numeric NOT NULL CHECK (amount_usd > 0),
    sign integer NOT NULL CHECK (sign IN (-1, 1)),
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS payment_adjustments_by_transaction
    ON payment_adjustments (transaction_id);

-- Missing preferences inherit the reaction rule or installation setting.
ALTER TABLE installations ADD COLUMN IF NOT EXISTS agent_preferences jsonb;
ALTER TABLE installations ADD COLUMN IF NOT EXISTS repository_settings jsonb;

-- Stable identity for repository preferences across GitHub renames.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS repository_id bigint;

-- SITE TRAFFIC, COUNTED ON THE BOX (spec 2026-10-22): how many visits each public page had in a
-- day, and which channel each came from. `diffox.service.traffic.Tally` keeps the counts in memory
-- and adds them here once a minute; nothing else writes these two tables.
--
-- THE PRIVACY LINE IS THE COLUMN LIST. A visit is never a row: a row is a day, a kind of
-- event, a public page's path, a channel's name and a COUNT. There is no column that could hold an
-- address, a user agent, a cookie value or an id for one visitor, so a writer in a hurry has nowhere
-- to put one — and `test_traffic_tally.py` asserts the exact column set, so adding one
-- is a visible edit in two places and not a convenience.
--
-- `n` IS POSITIVE, NEVER ZERO. A row exists because something was counted; a zero would be an
-- absence written as a value, and the page would print a row for it. A page with no visits that day
-- has no row, and `site_traffic_days` below says whether the day was counted at all.
--
-- THE LENGTH CHECKS ARE THE SECOND LINE, NOT THE FIRST. `seo.indexable` decides which paths are
-- counted, `traffic.normalise` what SHAPE a source name has, and `Tally.add` HOW MANY names a day can
-- add: a name outside the channel table is admitted for the first `MAX_NEW_SOURCES_PER_DAY` of the
-- day (per process) and counted under `(other)` after, so a stranger choosing names cannot grow this
-- table without limit. Shape alone is no bound — every string of the right shape is a name — and
-- nothing prunes a row. The checks bound the primary key's width if any of those is ever loosened,
-- and they refuse a whole flush rather than store a megabyte.
--
-- THE KIND LIST IS THIS FILE'S COPY OF `traffic.KINDS`, and it is a bootstrap's copy: this file
-- applies nothing to a table that already exists, so a network added to `traffic.NETWORKS` later
-- needs a real migration that replaces `site_traffic_kind_is_one_the_code_writes` (named for that
-- reason). `test_every_kind_the_code_writes_is_one_the_table_takes` reads a freshly built database,
-- so it catches this list and the code disagreeing, and cannot catch a table created before the edit.
CREATE TABLE IF NOT EXISTS site_traffic (
    day     date    NOT NULL,
    kind    text    NOT NULL,
    path    text    NOT NULL,
    source  text    NOT NULL,
    n       integer NOT NULL CHECK (n > 0),
    CONSTRAINT site_traffic_kind_is_one_the_code_writes
        CHECK (kind IN ('view', 'arrival', 'press', 'shown', 'shown_arrival', 'bot', 'install',
                        'share_x', 'share_linkedin')),
    CHECK (length(path) <= 512),
    CHECK (length(source) <= 64),
    PRIMARY KEY (day, kind, path, source)
);

-- `shown`, `shown_arrival` and `bot` (added 2026-11-07, `traffic.KINDS`): a page the browser showed and
-- said so, and a page a self-declared machine fetched, by its name. `install` (added 2026-11-08): an install
-- of the App that started on this site, under the channel the visit arrived by. The migration the comment above asks
-- for, written the way `webhook_deliveries_state_is_known` is: dropped and re-added under THE SAME NAME,
-- so a fresh database replaces the constraint it created a moment ago with an identical one, and an
-- existing one gets the change.
--
-- 🔴 RE-ADDED `NOT VALID`, BECAUSE A ROLLBACK RUNS THESE TWO STATEMENTS FROM THE OLDER FILE. That file puts
-- its own, narrower list back, and a CHECK added without `NOT VALID` scans every row already in the table:
-- one row of a kind the older list lacks and the rollback's schema step fails, which leaves the API and the
-- workers stopped (the box's deploy script). `NOT VALID` skips that scan and still refuses every
-- new row outside the list, which is all the older code needs, since it never writes the newer kinds.
-- `test_traffic_tally.test_a_rollback_puts_a_narrower_kind_list_back_over_rows_of_the_kind_it_lacks`
-- replays it. A release whose file re-adds it this way can be rolled back to from a release that writes a
-- new kind. The files before it scan instead: v0.130's list lacks `install`, which is why `install` joined
-- the list in v0.131 and was written from the release after it, and why a rollback from a release that
-- wrote installs goes to v0.131 and no further.
ALTER TABLE site_traffic
    DROP CONSTRAINT IF EXISTS site_traffic_kind_is_one_the_code_writes;
ALTER TABLE site_traffic
    ADD CONSTRAINT site_traffic_kind_is_one_the_code_writes
    CHECK (kind IN ('view', 'arrival', 'press', 'shown', 'shown_arrival', 'bot', 'install',
                    'share_x', 'share_linkedin')) NOT VALID;

-- THE RECORD THAT A DAY WAS COUNTED AT ALL, and the reason it is a table of its own. An empty day
-- and a counter that never ran are the same absence in `site_traffic`: no rows. This table tells
-- them apart — every flush upserts a row for today, and for every day it wrote counts for, even when
-- it has no counts, so a quiet day is a row with nothing under it and a day the counter was down is
-- no row at all. The Growth page prints the first as zero and the second as "—", because a missing
-- measurement is `None` and never `0` (`CLAUDE.md`, Records and observability).
--
-- `lost` IS A MEASUREMENT AND `DEFAULT 0` IS ITS HONEST VALUE HERE: the row exists only because a
-- flush wrote it, so 0 says "counted, and nothing was dropped" and the missing row is the unknown.
-- It is the increments the in-memory tally refused past its ceiling (`Tally`'s `max_keys`) or could
-- not put back after a failed write; a page that quotes a day's totals can quote what they leave
-- out. IT DOES NOT HOLD WHAT A RESTART TAKES: the tally is in memory, so a restart loses up to one
-- flush interval of counts and nothing here can know it. The rule-3 guard in
-- `test_schema.py` names `lost` as an exception, in code.
--
-- NO COLUMN HOLDS A TIME FINER THAN THE DAY, here or in `site_traffic` (the design's anti-goals). A
-- `first_at timestamptz` stood here once, the moment a day's first flush ran — which a request
-- wakes, so on a quiet day it was close to the time of that day's first visit. Nothing read it: the
-- day counting began is `min(day)`. The branch that added it was never deployed, so `IF NOT EXISTS`
-- has no older table to leave as it was.
CREATE TABLE IF NOT EXISTS site_traffic_days (
    day   date    PRIMARY KEY,
    lost  integer NOT NULL DEFAULT 0 CHECK (lost >= 0)
);

-- THE BASE BRANCH A REVIEW WAS MADE AGAINST (2026-10-25), by name (`ReviewTarget.base_ref`, without `origin/`), written
-- beside `complete` once the engine has run (`records.record_base_ref`). A later round is based incrementally only on a
-- published review made against the SAME base branch (`records.reviewed_heads`' `base_ref`): a pull request its author
-- retargeted from `main` to `release` kept its incremental base, and its next push was reviewed as a continuation of a
-- review read against another branch — another diff, another fork point, other rules.
--
-- NULL IS "COMPLETED BEFORE THIS COLUMN" (or by a rolled-back wheel), AND IT READS AS THE BRANCH THE PULL REQUEST'S OTHER
-- REVIEWS NAME, AND AS NONE ONCE ONE OF THEM NAMES ANOTHER: nothing can say which branch such a review was read against.
-- Reading NULL as "another branch" would make the next push of every pull request open across the deploy a review of the
-- whole pull request, charged as one; reading it as "every branch" let a retargeted pull request be based on a review
-- from before the deploy. `records.reviewed_heads` says what is left, and `record_base_ref` refuses to write a NULL.
-- `test_a_retargeted_pull_request_is_reviewed_from_its_new_base.py` holds the readings.
--
-- ADDITIVE AND SAFE TO ROLL BACK: nullable, no default, no CHECK, so nothing on the rows already there is validated or
-- rewritten, and the INSERTs of a rolled-back wheel do not name it (the deploy runbook, "Sürümler ve geri
-- dönüş"). The code that names it needs it, for `engine_runs.delivery_id`'s reason above: the deploy migrates before
-- it restarts a unit.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS base_ref text;

-- THE STATUS A REVIEW PUT IN THE MERGE BOX (2026-10-25): the description and the link `handler._label` posted, kept on
-- the review's row from the two values it returns (`handler._keep_label`, `records.record_status`). A pull request
-- retargeted away from the base a review was made against has that row replaced by the sentence that says so
-- (`handler._base_changed`, `d.base_changed`); retargeted back, the review's own row is put back from here, verbatim —
-- never derived a second time from findings, holds and settings that may have moved since.
--
-- NULL IS "NOTHING KEPT": a review published before these columns, or one whose write failed (the journal says so). Its
-- row is not put back when its base comes back, and the journal says that too. `status_url` is also NULL where `_label`
-- posted no link.
--
-- ADDITIVE AND SAFE TO ROLL BACK, for `base_ref`'s reason above: nullable, no default, no CHECK.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS status_description text;
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS status_url text;

-- THE REPO DIARY (2026-10-31, the repo diary design §5.2): what changed in a
-- customer's repository, one row per commit that landed. THE TABLES HOLD TITLES, LOGINS, GIT NAMES, TIMESTAMPS, COUNTS
-- AND PATHS — NEVER A DIFF, A FILE'S CONTENTS OR A PULL REQUEST'S BODY. A reader of this schema can see that there is
-- nowhere to put code, which is the point.
--
-- `changes`: `kind` is what the row is ('pr' or 'commit'); `state` is 'pending' while a commit waits to learn whether a
-- pull request owns it (`pending_pr` names the candidate) and 'final' after; `source` is 'live' for a webhook and
-- 'backfill' for history read later. `branch` is the branch a row LANDED ON: a pull request's base, a commit's pushed
-- branch, or the branch a backfill read it from — because a pending commit's settle decides release ownership by the
-- branch it arrived on (spec §4.2). `repository_id` is the key and `repo` the display name, because a rename changes
-- the second and never the first. `occurred_at` is GitHub's time and `utc_offset` the author's, in minutes.
--
-- NULL IS "NOT KNOWN" EVERYWHERE IT IS ALLOWED, AND NEVER 0: `files_changed`, `additions` and `deletions` are measured
-- counts, so a row whose diff was not read carries NULL and not "touched nothing"; `summary*` is NULL until the summary
-- job ran, and `summary_cost_usd` NULL means "no call was priced", which a free summary would spell 0; `review_id` is
-- NULL for a change nobody reviewed, and `ON DELETE SET NULL` lets a review be purged without taking its diary row.
-- `change_kind` is NULL until classified. `author_is_bot` is NOT NULL because it is derived from the login on arrival,
-- and no default, so an INSERT that forgot to derive it fails instead of recording a person.
--
-- `changes_one_per_commit` is what makes a redelivered webhook and an overlapping backfill the same row.
--
-- ADDITIVE AND SAFE TO ROLL BACK: new tables, nothing the code of a rolled-back wheel reads or writes
-- (the deploy runbook, "Sürümler ve geri dönüş"); the rows stay and the older wheel does not look at them.
CREATE TABLE IF NOT EXISTS changes (
    change_id        bigserial PRIMARY KEY,
    installation_id  bigint NOT NULL,
    repository_id    bigint NOT NULL,
    repo             text NOT NULL,
    sha              text NOT NULL,
    branch           text NOT NULL,
    kind             text NOT NULL CONSTRAINT changes_kind_is_pr_or_commit CHECK (kind IN ('pr', 'commit')),
    state            text NOT NULL CONSTRAINT changes_state_is_known CHECK (state IN ('pending', 'final')),
    source           text NOT NULL CONSTRAINT changes_source_is_known CHECK (source IN ('live', 'backfill')),
    pr_number        integer,
    pending_pr       integer,
    title            text,
    author_login     text,
    author_name      text,
    author_is_bot    boolean NOT NULL,
    merged_by_login  text,
    occurred_at      timestamptz NOT NULL,
    utc_offset       smallint,
    files_changed    integer,
    additions        integer,
    deletions        integer,
    paths            text[],
    areas            text[],
    change_kind      text CONSTRAINT changes_kind_is_one_of_five CHECK (change_kind IN ('feat', 'fix', 'docs', 'other', 'auto')),
    summary          text,
    summary_lang     text,
    summary_model    text,
    summary_cost_usd numeric,
    review_id        text REFERENCES reviews (review_id) ON DELETE SET NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT changes_one_per_commit UNIQUE (repository_id, sha)
);
-- The timeline reads one installation newest first; the settle job reads the pending rows of one repository oldest
-- first, and the partial index is as small as the pending set is. SAFE TO ROLL BACK: an index is only speed.
CREATE INDEX IF NOT EXISTS changes_by_installation_time ON changes (installation_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS changes_pending ON changes (repository_id, created_at) WHERE state = 'pending';

-- A RELEASE MARKER: the commit a release landed as. `tag` is NULL when the release was a pull request from the diary
-- branch to the default branch and nothing was tagged, and a tag and its release pull request are ONE marker, which
-- is what `releases_one_per_commit` says — the second writer for a sha finds the row there and does not add another.
-- `released_at` is GITHUB'S time (the tag's or the merge's), not ours, so a backfill places a release where it
-- happened and `created_at` says when we learned of it. `pr_number` is NULL for a tag with no pull request.
-- `merged_at` is the release PULL REQUEST'S own merge time, NULL for a tag-only marker: it is what says whether a commit
-- that reached the diary branch was brought by the release or was there before it (a causal rule, see `diary_store`),
-- and `released_at` cannot say it, because a tag's commit time can pull that one earlier.
--
-- ADDITIVE AND SAFE TO ROLL BACK, for the `changes` reason above.
CREATE TABLE IF NOT EXISTS releases (
    release_id      bigserial PRIMARY KEY,
    installation_id bigint NOT NULL,
    repository_id   bigint NOT NULL,
    tag             text,
    sha             text NOT NULL,
    pr_number       integer,
    released_at     timestamptz NOT NULL,
    merged_at       timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT releases_one_per_commit UNIQUE (repository_id, sha)
);

-- ONE BACKFILL PER REPOSITORY, AND ITS PROGRESS: the history of a repository read in chunks, so a stopped or failed
-- run says where it got to. `cursor` is NULL before the first chunk and after the last. `chunks` and `recorded` are
-- NOT NULL with NO DEFAULT because every INSERT writes 0 for both: the row exists because a backfill was queued, so 0
-- says "queued, nothing read yet", and the INSERT stating it is the difference between that and a counter nobody
-- set — rule 3 of `test_schema.py` stays clean without an exemption. `cut` is TRUE when the run
-- stopped at its bound with history left, so "everything" and "the newest part" are told apart. `finished_at` is NULL
-- while the run has not ended; `error` is NULL unless the run failed, or stopped for a reason of its own (a repository
-- GitHub no longer shows), and holds that reason, never a response body. A stop by a block leaves it NULL.
--
-- ADDITIVE AND SAFE TO ROLL BACK, for the `changes` reason above.
CREATE TABLE IF NOT EXISTS diary_backfills (
    installation_id bigint NOT NULL,
    repository_id   bigint NOT NULL,
    repo            text NOT NULL,
    state           text NOT NULL CONSTRAINT diary_backfills_state_is_known
        CHECK (state IN ('queued', 'running', 'done', 'failed', 'stopped')),
    since           timestamptz NOT NULL,
    cursor          text,
    chunks          integer NOT NULL,
    recorded        integer NOT NULL,
    cut             boolean NOT NULL DEFAULT false,
    started_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    error           text,
    PRIMARY KEY (installation_id, repository_id)
);

-- THE BRANCH A REPOSITORY'S DIARY LIVES ON, derived once and kept: the front door must read it with ONE indexed SELECT
-- on the webhook's hot path, and spec §5.2 names no other home for it. `default_branch` is what GitHub said it was
-- when `derived_at`; `diary_branch` is what the rules in `diffox.service.diary` made of it. `counted` is how many
-- commits the derivation looked at, and NULL means it did not count (a repository too young to have any) and not
-- that it counted none. `flip_candidate` is a branch the LAST derivation named in place of `diary_branch`: a flip
-- re-reads ninety days, so it waits for a second derivation in a row to name the same branch (`diary_jobs`), and
-- NULL is "the last derivation agreed with the stored branch".
--
-- ADDITIVE AND SAFE TO ROLL BACK, for the `changes` reason above.
CREATE TABLE IF NOT EXISTS diary_branches (
    repository_id   bigint PRIMARY KEY,
    installation_id bigint NOT NULL,
    default_branch  text NOT NULL,
    diary_branch    text NOT NULL,
    counted         integer,
    derived_at      timestamptz NOT NULL,
    flip_candidate  text
);

-- WHEN A QUEUED DELIVERY MAY FIRST BE CLAIMED: the settle of a pending commit waits for the pull request that may own
-- it to arrive, and a delivery enqueued with a `not_before` is not handed out before that time.
--
-- NULL IS "CLAIMABLE NOW", which is every delivery written before this column and every one that waits for nothing.
-- ADDITIVE AND SAFE TO ROLL BACK, for `base_ref`'s reason above: nullable, no default, no CHECK, and the INSERTs of a
-- rolled-back wheel do not name it.
ALTER TABLE webhook_deliveries ADD COLUMN IF NOT EXISTS not_before timestamptz;

-- `releases.merged_at` for a database that already has the table: nullable, no default, no CHECK, and the INSERTs of a
-- rolled-back wheel do not name it. ADDITIVE AND SAFE TO ROLL BACK, for `not_before`'s reason above.
ALTER TABLE releases ADD COLUMN IF NOT EXISTS merged_at timestamptz;

-- `diary_branches.flip_candidate` for a database that already has the table: nullable, no default, no CHECK, and the
-- upsert of a rolled-back wheel does not name it. ADDITIVE AND SAFE TO ROLL BACK, for `not_before`'s reason above.
ALTER TABLE diary_branches ADD COLUMN IF NOT EXISTS flip_candidate text;

-- THE REDRAWN COMMENT'S FIXED CHECK (spec 2026-11-02, R4): an earlier finding a later round CHECKED and called fixed —
-- when (`fixed_at`), at which head (`fixed_sha`), and the title its comment opened with (`fixed_title`), which the
-- summary's "Düzeltilenler" fold lists on every round after (`records.fixed_in`). The check's evidence stays on GitHub,
-- in the line under the finding. Keyed by the THREAD, like `addressed_notice_at`: every row that shares the comment.
-- ADDITIVE AND SAFE TO ROLL BACK, for `not_before`'s reason above: nullable, no default, no CHECK, and the INSERTs of a
-- rolled-back wheel do not name them.
ALTER TABLE findings ADD COLUMN IF NOT EXISTS fixed_at timestamptz;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS fixed_sha text;
ALTER TABLE findings ADD COLUMN IF NOT EXISTS fixed_title text;
-- AND WHICH ROUND CLOSED IT (`fixed_review`, a `reviews.review_id`): the summary's last-round line counts the closes of
-- its own round, and a retry of that round is the same review — so the record answers it, never the attempt's memory.
ALTER TABLE findings ADD COLUMN IF NOT EXISTS fixed_review text;
-- AND WHAT THE CHECK WAS LAST ASKED OVER, WHEN IT DID NOT CALL THE FINDING FIXED (`fixed_asked`, a digest of the file at
-- that head and the thread's replies, `handler._asked_digest`): a later round asks again only when one of them changed.
-- Without it a finding whose file had changed once was asked on every round while the pull request stayed open, and a
-- "still present" was written nowhere (v0.137's release review). Keyed by the THREAD, like `fixed_at`. ADDITIVE AND SAFE
-- TO ROLL BACK, for `not_before`'s reason above.
ALTER TABLE findings ADD COLUMN IF NOT EXISTS fixed_asked text;

-- THE SUMMARY LEDGER (repo diary P2, the repo diary design §5.4): every model call and
-- every skip that decides whether a change gets its one sentence. THE ROWS HOLD COUNTS, A MODEL ID, A LANGUAGE CODE, A
-- CODE WORD OR AN EXCEPTION CLASS, AND A PRICE — NEVER A PROMPT, A DIFF EXCERPT, A PULL REQUEST'S BODY OR A REPLY. The one
-- stored sentence is `changes.summary`; this table says what it took to get there, or why there is none.
--
-- `attempt` is 1..N for a model call (the prompt allows `diary.SUMMARY_CALLS`), 0 for a skip, and -1 for the `error` row,
-- of which a change has one: an error is a record, never a settlement, so a requeue reads the ledger and tries again.
-- `outcome` is 'ok' (a sentence was written), 'invalid' (a reply the validator refused), 'error' (the call or a read
-- failed), 'refused' (the API refused the request: a 400 that is neither a billing lapse nor a limit) or 'skipped' (a
-- reason, no call). Two 'invalid' rows settle a change on their own, without a 'refused' row (`diary_summary.settled`). `reason` is a code
-- word of `diary_summary.SKIP_REASONS` or a violation of `diary_summary.VIOLATIONS` or an exception class, and is NULL for
-- `ok`. `lang` is the code the prompt asked for and is NULL on a skip. A call that was sent carries its tokens and its
-- price; one that was not (a skip, an `error` before the call) carries NULL, which is "not measured" and never 0, so
-- `input_tokens`, `output_tokens`, `cost_usd` and `seconds` have no default (`test_schema.py`, rule 3).
-- `source` is the change's own, because the ceilings count a backfill's calls and a live change is never refused for them.
-- WHAT THE CEILINGS COUNT is the backfill rows that carry input tokens, and nothing else (`diary_store.backfill_calls`, the
-- partial index below, the summaries' production read, section 6). A call that died after its stream opened is an
-- `invalid` row with no figures when the client measured none: it may have been billed and the ceilings do not count it.
-- The per-change bound (`diary.SUMMARY_CALLS`) still holds for it; only the abuse ceilings read low.
--
-- `summary_calls_one_per_attempt` makes a redelivered job and a retry the same row. The ledger is the diary's: it goes with
-- an uninstalled installation (`diary_store.forget_uninstalled_diary`) and moves with a repository.
--
-- ADDITIVE AND SAFE TO ROLL BACK, for the `changes` reason above: a new table that no earlier wheel reads or writes.
CREATE TABLE IF NOT EXISTS summary_calls (
    call_id         bigserial PRIMARY KEY,
    installation_id bigint NOT NULL,
    repository_id   bigint NOT NULL,
    sha             text NOT NULL,
    row_kind        text NOT NULL CONSTRAINT summary_calls_row_kind_is_pr_or_commit CHECK (row_kind IN ('pr', 'commit')),
    source          text NOT NULL CONSTRAINT summary_calls_source_is_known CHECK (source IN ('live', 'backfill')),
    attempt         smallint NOT NULL,
    outcome         text NOT NULL CONSTRAINT summary_calls_outcome_is_known
        CHECK (outcome IN ('ok', 'invalid', 'error', 'refused', 'skipped')),
    reason          text,
    model           text,
    lang            text,
    input_tokens    integer,
    output_tokens   integer,
    cost_usd        numeric,
    stop_reason     text,
    seconds         numeric,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT summary_calls_one_per_attempt UNIQUE (repository_id, sha, row_kind, attempt)
);
-- What `diary_store.backfill_calls` counts on every backfill decision: the backfill rows that carry input tokens (the header
-- above says what that leaves out). The partial index is as small as that set is. SAFE TO ROLL BACK: an index is only speed.
CREATE INDEX IF NOT EXISTS summary_calls_backfill_sent ON summary_calls (installation_id, repository_id)
    WHERE source = 'backfill' AND input_tokens IS NOT NULL;

-- THE CONSOLE'S QUESTIONS (2026-11-05, build plan part 1, "Sor"): one row per question a person asked about one repository
-- in the console, and what the job that answered it wrote (`service/ask_store.py` writes and reads every row; the answer is
-- `look/ask.py`'s, run by `service/ask_job.py`). A conversation is the questions that share `conversation_id`, which is the
-- first question's own id. `delivery_id` is the job's row in `webhook_deliveries` (`identity.console_ask_id`), so a page can
-- tell a question still waiting from one whose job the queue gave up on or a block refused — the job writes `failed`
-- itself on every failure it can see, and a job that never ran writes nothing.
--
-- KEPT 30 DAYS AND THEN DELETED (`ask_store.forget_old`, hourly, `deliveries.main`), the build plan's retention. The charge
-- stays in `balance_events` (`kind = 'question'`, `reference = 'question:<id>'`), because money history is the ledger's.
--
-- NULL IS "NOT KNOWN" EVERYWHERE IT IS ALLOWED, AND NEVER 0: every figure the job measures (`tool_calls`, `searches`,
-- `files_read`, `changes_read`, `cost_usd`, `seconds`) is NULL until it ran, and `cost_usd` stays NULL for a run whose calls
-- could not all be priced, which `charged_usd` then states at the book's typical price (`price_version` says so). No
-- default on any of them (`test_schema.py`, rule 3). `feedback` is NULL until the asker pressed a thumb.
-- `revised` is whether the second look at the citations changed the answer (`look.ask.check_citations`): NULL when it did
-- not run (it failed, or nothing was answered), so a page or a count can tell "checked, nothing to fix" from "not checked".
-- `cited` is what the answer cites that the job found in the tree (`look.ask.cited`): files and lines, commits, and the
-- lines of the first file as the page shows them, a credential masked — the tree itself is never kept. NULL on an answered
-- question is "the citations could not be read" (the answer is kept without sources), never "it cited nothing".
--
-- ADDITIVE AND SAFE TO ROLL BACK: a new table no earlier wheel reads or writes, and an index on `balance_events` that only
-- constrains rows of a kind no earlier wheel writes.
CREATE TABLE IF NOT EXISTS console_questions (
    question_id      bigserial PRIMARY KEY,
    conversation_id  bigint NOT NULL,
    delivery_id      text NOT NULL CONSTRAINT console_questions_one_job UNIQUE,
    installation_id  bigint NOT NULL,
    repository_id    bigint NOT NULL,
    repo             text NOT NULL,
    asked_by_id      bigint NOT NULL,
    asked_by_login   text NOT NULL,
    question         text NOT NULL,
    lang             text NOT NULL,
    state            text NOT NULL CONSTRAINT console_questions_state_is_known
        CHECK (state IN ('pending', 'answered', 'failed')),
    answer           text,
    source           text CONSTRAINT console_questions_source_is_known CHECK (source IN ('tool', 'text')),
    translated       boolean,
    revised          boolean,
    cited            jsonb,
    branch           text,
    head_sha         text,
    tool_calls       integer,
    searches         integer,
    files_read       integer,
    changes_read     integer,
    cost_usd         numeric,
    charged_usd      numeric,
    price_version    text,
    seconds          numeric,
    error            text,
    feedback         smallint CONSTRAINT console_questions_feedback_is_a_thumb CHECK (feedback IN (-1, 1)),
    asked_at         timestamptz NOT NULL DEFAULT now(),
    answered_at      timestamptz
);
-- A conversation reads in order; a person's recent conversations read newest first; the hourly purge reads by age.
-- SAFE TO ROLL BACK: an index is only speed.
CREATE INDEX IF NOT EXISTS console_questions_by_conversation ON console_questions (conversation_id, question_id);
CREATE INDEX IF NOT EXISTS console_questions_by_asker ON console_questions (installation_id, asked_by_id, asked_at DESC);
CREATE INDEX IF NOT EXISTS console_questions_by_age ON console_questions (asked_at);
-- ONE CHARGE PER QUESTION: a job released back to `pending` and claimed again reaches the charge twice, and the ledger's
-- own `one_charge_per_review_and_kind` covers only rows with a `review_id` (`records.settle_question_price`).
CREATE UNIQUE INDEX IF NOT EXISTS one_charge_per_question ON balance_events (reference) WHERE kind = 'question';

-- THE CONSOLE'S SECURITY CHECKS (2026-11-07, build plan part 2): one row per scan of one repository's default branch, and
-- what the three deterministic checks found in it (`security/`, run by `service/scan_job.py`; `service/scan_store.py`
-- writes and reads every row). No model reads anything here. `delivery_id` is the job's row in `webhook_deliveries`, so a
-- page can tell a scan still waiting from one the queue gave up on — the job writes `failed` itself on every failure it
-- can see, and a job that never ran writes nothing.
--
-- KEPT WHILE IT IS THE LATEST, AND AT MOST 30 DAYS: a finished scan deletes the older scans of its repository
-- (`scan_store.finish`), the daily refresh rematches the latest one's dependencies and rescans what is a week old
-- (`diffox-osv-refresh`), and the hourly errand deletes anything older than 30 days (`scan_store.forget_old`), which is how
-- an uninstalled or blocked account's reports go. The tree itself is never kept; `package_list` is the dependency list
-- the daily rematch needs (`deps.list_entry`: ecosystem, name, version, dev, lockfile), and `shown` is a line as the
-- report shows it, every credential masked.
--
-- NULL IS "NOT MEASURED" EVERYWHERE, AND NEVER 0 (`test_schema.py`, rule 3): every figure is NULL until the
-- scan read it. `lockfiles` empty with `packages` NULL is a scan that did not get that far; `lockfiles` empty with
-- `packages` 0 is a tree with no lockfile, which the report says in words.
--
-- ADDITIVE AND SAFE TO ROLL BACK: two new tables no earlier wheel reads or writes.
CREATE TABLE IF NOT EXISTS repo_scans (
    scan_id          bigserial PRIMARY KEY,
    installation_id  bigint NOT NULL,
    repository_id    bigint NOT NULL,
    repo             text NOT NULL,
    delivery_id      text CONSTRAINT repo_scans_one_job UNIQUE,
    state            text NOT NULL CONSTRAINT repo_scans_state_is_known CHECK (state IN ('pending', 'done', 'failed')),
    error            text,
    branch           text,
    head_sha         text,
    files            integer,
    lines            integer,
    config_files     integer,
    lockfiles        text[],
    packages         integer,
    ecosystems       text[],
    package_list     text[],
    left_out         integer,
    seconds          numeric,
    queued_at        timestamptz NOT NULL DEFAULT now(),
    scanned_at       timestamptz,
    rematched_at     timestamptz
);
CREATE INDEX IF NOT EXISTS repo_scans_latest ON repo_scans (installation_id, repository_id, scan_id DESC);
CREATE INDEX IF NOT EXISTS repo_scans_by_age ON repo_scans (queued_at);
-- WHO ASKED FOR THE CHECK (2026-12-08, the API's security writes): the GitHub user id of the person who pressed for it, as
-- `code_scans.requested_by` keeps for a code scan. NULL for one a push or the server queued, and for every row from before
-- the column: nobody was recorded, which is not nobody asking.
ALTER TABLE repo_scans ADD COLUMN IF NOT EXISTS requested_by bigint;

CREATE TABLE IF NOT EXISTS scan_items (
    item_id     bigserial PRIMARY KEY,
    scan_id     bigint NOT NULL REFERENCES repo_scans (scan_id) ON DELETE CASCADE,
    kind        text NOT NULL CONSTRAINT scan_items_kind_is_known CHECK (kind IN ('secret', 'agent', 'dependency')),
    rule        text NOT NULL,
    severity    text NOT NULL
        CONSTRAINT scan_items_severity_is_known CHECK (severity IN ('critical', 'high', 'medium', 'low', 'info', 'unknown')),
    path        text NOT NULL,
    line        integer,
    shown       text NOT NULL,
    ecosystem   text,
    package     text,
    version     text,
    fixed       text,
    advisories  text[],
    dev         boolean
);
CREATE INDEX IF NOT EXISTS scan_items_of_scan ON scan_items (scan_id);

-- THE CONSOLE'S CODE SCANS (2026-11-09, build plan part 3): one row per scan of one repository's default branch by a model
-- (`look/scan.py`, run by `service/code_scan_job.py`; `service/code_scan_store.py` writes and reads every row), and the
-- findings it kept. `delivery_id` is the job's row in `webhook_deliveries`, as in `repo_scans`, so a page can tell a scan
-- still waiting from one the queue gave up on. `product` is the review book's mode the repository was on when the scan was
-- asked for, which names the scan's seat and its price book (`pricing.SCAN_BOOKS`); `lang` is the language its findings
-- are written in.
--
-- KEPT WHILE IT IS THE LATEST, AND AT MOST 30 DAYS, as `repo_scans` is: a finished scan deletes the older scans of its
-- repository (`code_scan_store.settle`), and the hourly errand deletes anything older (`code_scan_store.forget_old`). The
-- charge stays in the ledger (`one_charge_per_code_scan`). The tree is never kept; `excerpt` is the lines a finding names
-- as a page shows them, every credential masked.
--
-- NULL IS "NOT MEASURED", NEVER 0: a figure is NULL until the scan measured it, so a scan that failed before the model ran
-- reads NULL calls and NULL cost, and a scan that ran and kept nothing reads `findings` 0.
--
-- ADDITIVE AND SAFE TO ROLL BACK: new tables no earlier wheel reads or writes, and a `balance_events` kind no earlier wheel
-- words, which its ledger reads as a plain balance movement (`console_billing._movement`). A later release that widens one
-- of these CHECKs writes none of the new values until the release after it.
CREATE TABLE IF NOT EXISTS code_scans (
    scan_id          bigserial PRIMARY KEY,
    installation_id  bigint NOT NULL,
    repository_id    bigint NOT NULL,
    repo             text NOT NULL,
    delivery_id      text CONSTRAINT code_scans_one_job UNIQUE,
    product          text NOT NULL CONSTRAINT code_scans_product_is_known CHECK (product IN ('normal', 'ultra')),
    lang             text NOT NULL,
    trigger          text NOT NULL CONSTRAINT code_scans_trigger_is_known CHECK (trigger IN ('manual', 'auto', 'ask')),
    requested_by     bigint,
    state            text NOT NULL CONSTRAINT code_scans_state_is_known CHECK (state IN ('pending', 'done', 'failed')),
    error            text,
    branch           text,
    head_sha         text,
    model            text,
    calls            integer,
    findings         integer,
    dropped          integer,
    cost_usd         numeric,
    charged_usd      numeric,
    price_version    text,
    seconds          numeric,
    queued_at        timestamptz NOT NULL DEFAULT now(),
    scanned_at       timestamptz
);
CREATE INDEX IF NOT EXISTS code_scans_latest ON code_scans (installation_id, repository_id, scan_id DESC);
CREATE INDEX IF NOT EXISTS code_scans_by_age ON code_scans (queued_at);

CREATE TABLE IF NOT EXISTS code_findings (
    finding_id     bigserial PRIMARY KEY,
    scan_id        bigint NOT NULL REFERENCES code_scans (scan_id) ON DELETE CASCADE,
    rank           integer NOT NULL,
    severity       text NOT NULL
        CONSTRAINT code_findings_severity_is_known CHECK (severity IN ('critical', 'high', 'medium', 'low')),
    title          text NOT NULL,
    path           text NOT NULL,
    line_start     integer NOT NULL,
    line_end       integer NOT NULL,
    cwe            text NOT NULL,
    class          text NOT NULL,
    excerpt        jsonb NOT NULL,
    attacker_path  text NOT NULL,
    impact         text NOT NULL,
    fix            text NOT NULL,
    lang           text NOT NULL
);
CREATE INDEX IF NOT EXISTS code_findings_of_scan ON code_findings (scan_id);

-- A CODE FINDING STAYS UNTIL ITS CODE CHANGES OR THE READER CLOSES IT. Two scans of the same
-- code agree on a third of what they find (measured 2026-11-12), so a finding the next scan did
-- not report again is not a finding that went away. The job (`code_scan_job`) writes the latest scan's whole list:
-- `state` says how each row got there.
-- - `found`: this scan reported it, and so did an earlier one (or there was no earlier one).
-- - `new`: this scan reported it and the earlier scan did not.
-- - `kept`: an earlier scan reported it, this one did not, and its lines are still in the code.
-- - `gone`: an earlier scan reported it, this one did not, and its lines changed. The report draws it once, under
--   "Düzeltilmiş görünen".
-- `first_seen_at` is when a scan first reported it. NULL is a row from before this column; the page reads it as unknown and
-- says no date.
--
-- ADDITIVE AND SAFE TO ROLL BACK: an earlier wheel reads neither column. It would draw a `gone` row as an open finding until the
-- next scan, which is wrong but harmless.
ALTER TABLE code_findings ADD COLUMN IF NOT EXISTS state text NOT NULL DEFAULT 'found';
ALTER TABLE code_findings ADD COLUMN IF NOT EXISTS first_seen_at timestamptz;
DO $$ BEGIN
    ALTER TABLE code_findings ADD CONSTRAINT code_findings_state_is_known CHECK (state IN ('found', 'new', 'kept', 'gone'));
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- THE CODE FINDINGS A READER CLOSED (one click, no reason asked), keyed by the finding's
-- `fingerprint`: a hash of its file and of the lines it names (`code_scan_store.fingerprint`).
-- - The same code found again on a later scan stays closed.
-- - Changed code is a different fingerprint, so a finding found there again is open again.
-- - "Geri aç" deletes the row.
-- Kept while the repository has scans: `code_scan_store.forget_old` deletes the closures of a repository it left without any.
-- ADDITIVE AND SAFE TO ROLL BACK: a new table no earlier wheel reads.
CREATE TABLE IF NOT EXISTS code_finding_closures (
    installation_id  bigint NOT NULL,
    repository_id    bigint NOT NULL,
    fingerprint      text NOT NULL,
    closed_by        bigint,
    closed_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (installation_id, repository_id, fingerprint)
);

-- ONE CHARGE PER CODE SCAN, for `one_charge_per_question`'s reason (`records.settle_code_scan_price`).
CREATE UNIQUE INDEX IF NOT EXISTS one_charge_per_code_scan ON balance_events (reference) WHERE kind = 'code_scan';


-- A CUSTOMER'S OWN PROVIDER KEY (2026-11-19), sealed (`service/vault.py`). One row per installation and provider, and
-- no row is "has not given one": the review then runs as it did before there was such a thing.
--
-- A TABLE OF ITS OWN AND NOT COLUMNS ON `installations`, for three reasons. A reinstall copies an installation's
-- settings to its new id by naming columns (`records.remember_installation`), and a key must not travel that way: its
-- seal is bound to the installation's id and would not open under another. An uninstall keeps the `installations` row
-- and must not keep the key (`records.forget_installation` deletes it here). And every statement that reads the wide
-- row would otherwise carry a secret past whatever it was written for.
--
-- 🔴 `sealed` IS NOT THE KEY AND NOTHING IN THIS DATABASE OPENS IT. It is the key sealed under the public half of a
-- pair whose private half is a file on the worker's machine, with this row's `installation_id` and `provider` in the
-- seal's label, so a row copied or rewritten to another installation opens nowhere. A dump, a backup and a query hold
-- nothing a provider would accept. The CHECK is the scheme's prefix, so a value that is not a seal of this scheme (a
-- key written in the clear by a writer that skipped the vault, above all) is refused here.
--
-- `tail` IS THE LAST FOUR CHARACTERS, IN THE CLEAR, for the page that shows which key is stored. `vault.checked`
-- refuses a key shorter than twenty, so four characters are a fifth of the shortest key at most.
--
-- NO FOREIGN KEY TO `installations`, like every other table that names an installation here: the reference would
-- take a lock on that table when this one is created, and a deploy waits behind every review in flight for it.
-- `records.keep_provider_key` is the one writer and reads the installation's row, locked, before it writes.
CREATE TABLE IF NOT EXISTS provider_keys (
    installation_id  bigint NOT NULL,
    provider         text NOT NULL
        CONSTRAINT provider_keys_provider_is_known CHECK (provider = 'anthropic'),
    sealed           text NOT NULL
        CONSTRAINT provider_keys_sealed_is_a_seal CHECK (sealed LIKE 'v1.%.%'),
    tail             text NOT NULL
        CONSTRAINT provider_keys_tail_is_four CHECK (char_length(tail) = 4),
    set_at           timestamptz NOT NULL DEFAULT now(),
    -- WHO TYPED IT, as GitHub named them at that moment. Nullable: the operator can store one for an account too.
    set_by_id        bigint,
    set_by_login     text,
    PRIMARY KEY (installation_id, provider)
);

-- WHOSE KEY A REVIEW'S MODEL CALLS WENT OUT ON (2026-11-19): 'customer' for a review that ran on its installation's
-- own key (`provider_keys`, `handler._own_key`), NULL for one that ran on the operator's — which is every row from
-- before this column, so NULL needs no backfill and 'operator' is NOT a value: it would be a second spelling of NULL
-- that every reader had to remember (`default_product`'s note). Written by the run that spends, where its spend is
-- reserved, and by no delivery that returns before that: a second delivery on a published head changes nothing here.
-- Both values are written, so a row an earlier run left unpublished says what the LATER run spent. A review that ran on
-- a customer's key is one the operator did not pay a provider for, and nothing else in this table could say so: the
-- ledger rows name a key by its variable, and both owners' keys travel under one name.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS key_owner text;
DO $$ BEGIN
    ALTER TABLE reviews ADD CONSTRAINT reviews_key_owner_is_known
        CHECK (key_owner IS NULL OR key_owner = 'customer');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- WHO OPENED A REVIEW'S PULL REQUEST (2026-12-11, for the console's cost screen): the login the delivery's pull request
-- or issue names (`identity.ReviewTarget.author`), written where the spend is reserved (`records.record_author`). The diary
-- knows a pull request's author only once it merges (`changes.author_login`), so a review of one still open, or closed
-- unmerged, was filed under nobody. NULL for every row from before this column and for a payload that named nobody: no
-- backfill, because nothing kept the payloads (`webhook_deliveries.body_forgotten_at`). ADDITIVE AND SAFE TO ROLL BACK.
ALTER TABLE reviews ADD COLUMN IF NOT EXISTS author_login text;

-- THE SAME ANSWER FOR THE CONSOLE'S TWO PAID JOBS (2026-11-19), a question and a code scan, in `reviews.key_owner`'s
-- two values and for its reason: 'customer' for one that ran on its installation's own key, NULL for one on the
-- operator's and for every row from before the column. Written with the row's ending, answered or failed, and only
-- once a client stood on the key (`ask_job.run`, `code_scan_job.run`): a job that failed before that spent nobody's
-- key and says nothing of one. A code scan's row is deleted when a later scan of its repository settles; what is
-- kept is the latest scan's answer.
ALTER TABLE console_questions ADD COLUMN IF NOT EXISTS key_owner text;
DO $$ BEGIN
    ALTER TABLE console_questions ADD CONSTRAINT console_questions_key_owner_is_known
        CHECK (key_owner IS NULL OR key_owner = 'customer');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
ALTER TABLE code_scans ADD COLUMN IF NOT EXISTS key_owner text;
DO $$ BEGIN
    ALTER TABLE code_scans ADD CONSTRAINT code_scans_key_owner_is_known
        CHECK (key_owner IS NULL OR key_owner = 'customer');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- AND FOR THE REPOSITORY DIARY'S SUMMARY CALLS (2026-11-19): whose key each call that was SENT went out on, in the same
-- two values. A skip and the `error` row (attempts below 1) sent nothing and stay NULL, as every row from before the
-- column does. One change's calls can differ: an installation that stores its key between two attempts is summarised on
-- the operator's key the first time and on its own the second, and each row says its own.
ALTER TABLE summary_calls ADD COLUMN IF NOT EXISTS key_owner text;
DO $$ BEGIN
    ALTER TABLE summary_calls ADD CONSTRAINT summary_calls_key_owner_is_known
        CHECK (key_owner IS NULL OR key_owner = 'customer');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- THE CONSOLE'S SIGN-IN THROUGH THE API (`api_auth`, 2026-12-06): four tables beside `user_sessions`, which the
-- server-rendered console keeps using unchanged. A console on another origin cannot carry this server's cookie, so it
-- signs in with OAuth's authorization code and PKCE and holds two opaque tokens: an access token that lives 15 minutes
-- and a refresh token that is spent on every use. The GitHub user token stays here, as it does in `user_sessions`,
-- and never reaches the browser. Every token and code is stored as its sha256 and never as itself, so a copy of these
-- tables signs nobody in. No IP address is stored anywhere in them.

-- ONE ROW PER SIGN-IN, the token family every later pair descends from. `expires_at` is the family's absolute end,
-- no later than GitHub's own token's (`login.session_hours`), so no refresh outlives the token the refresh asks GitHub
-- with. A REVOKED FAMILY HOLDS NO GITHUB TOKEN: revoking wipes it in the same statement, and the CHECK is what keeps
-- a later writer from revoking a family and leaving the token behind.
CREATE TABLE IF NOT EXISTS api_sessions (
    family_id        bigserial PRIMARY KEY,
    github_user_id   bigint NOT NULL,
    login            text NOT NULL,
    token            text,
    -- The console origin the sign-in returned to: the `redirect_uri`'s, one of `Settings.console_origins`.
    origin           text NOT NULL,
    created_at       timestamptz NOT NULL,
    expires_at       timestamptz NOT NULL,
    revoked_at       timestamptz,
    revoked_reason   text
        CONSTRAINT api_sessions_revoked_reason_is_known
        CHECK (revoked_reason IN ('signed_out', 'github_revoked', 'refresh_reused', 'code_reused', 'code_refused')),
    CONSTRAINT api_sessions_a_revocation_says_why CHECK ((revoked_at IS NULL) = (revoked_reason IS NULL)),
    CONSTRAINT api_sessions_a_revoked_family_holds_no_token CHECK (revoked_at IS NULL OR token IS NULL)
);
CREATE INDEX IF NOT EXISTS api_sessions_by_expiry ON api_sessions (expires_at);

-- ONE ROW PER TOKEN PAIR A FAMILY WAS ISSUED, KEPT AFTER ITS REFRESH TOKEN IS SPENT. That is what tells a refresh token
-- presented twice from one nobody ever issued: a spent pair (`rotated_at` set) whose refresh token comes back is a
-- copy in somebody else's hands, and the whole family is revoked (`refresh_reused`). A family is at most
-- `login.SESSION_HOURS` long, so it holds a few dozen of these at most, and they go with it.
CREATE TABLE IF NOT EXISTS api_tokens (
    refresh_hash       text PRIMARY KEY,
    access_hash        text NOT NULL UNIQUE,
    family_id          bigint NOT NULL REFERENCES api_sessions (family_id) ON DELETE CASCADE,
    issued_at          timestamptz NOT NULL,
    access_expires_at  timestamptz NOT NULL,
    rotated_at         timestamptz
);
CREATE INDEX IF NOT EXISTS api_tokens_by_family ON api_tokens (family_id);

-- THE ONE-TIME CODE THE CALLBACK HANDS THE CONSOLE, which the console trades for its first pair together with the PKCE
-- verifier only it holds. Sixty seconds, one use: a code presented again revokes the family it opened
-- (`code_reused`), as OAuth 2.1 asks, because the second presenter is somebody who copied it.
CREATE TABLE IF NOT EXISTS oauth_codes (
    code_hash        text PRIMARY KEY,
    family_id        bigint NOT NULL REFERENCES api_sessions (family_id) ON DELETE CASCADE,
    redirect_uri     text NOT NULL,
    code_challenge   text NOT NULL,
    expires_at       timestamptz NOT NULL,
    used_at          timestamptz
);
CREATE INDEX IF NOT EXISTS oauth_codes_by_family ON oauth_codes (family_id);

-- WHAT HAPPENED TO A SIGN-IN, kept after the session is gone: a record that ends with its session cannot say what
-- ended it. `family_id` is not a foreign key for that reason. Who, what and from which console, and never from which
-- address.
CREATE TABLE IF NOT EXISTS auth_events (
    seq              bigserial PRIMARY KEY,
    at               timestamptz NOT NULL,
    github_user_id   bigint NOT NULL,
    login            text NOT NULL,
    event            text NOT NULL
        CONSTRAINT auth_events_event_is_known
        CHECK (event IN ('signed_in', 'refreshed', 'signed_out', 'github_revoked', 'refresh_reused',
                         'code_reused', 'code_refused')),
    origin           text,
    family_id        bigint
);
CREATE INDEX IF NOT EXISTS auth_events_by_person ON auth_events (github_user_id, at DESC);

-- WHICH ACCOUNTS A SIGN-IN MAY READ, AND AS WHAT (`api_roles`, 2026-12-07): GitHub's answer, asked at the sign-in and
-- again at every refresh and replaced whole each time, so it is at most one access token's life old. The console's
-- every request reads this instead of asking GitHub again: one screen is several requests, and asking GitHub for the
-- list and for each organization's membership on every one of them spends the person's GitHub rate limit by the
-- screen. A write that needs an owner's role asks GitHub live; this answers reads.
--
-- `accounts_read_at` NULL IS "NEVER ASKED", NOT "NO ACCOUNTS": a sign-in GitHub lists nothing for has the time and no
-- rows, and one opened before this column existed has neither, so the API sends it to refresh instead of answering it
-- an empty list.
ALTER TABLE api_sessions ADD COLUMN IF NOT EXISTS accounts_read_at timestamptz;

-- ONE ROW PER ACCOUNT THE SIGN-IN MAY READ. `installation_id` is not a foreign key: GitHub lists an installation a
-- moment before its `installations` row is written, and that account is the person's to see while it arrives.
CREATE TABLE IF NOT EXISTS api_accounts (
    family_id        bigint NOT NULL REFERENCES api_sessions (family_id) ON DELETE CASCADE,
    installation_id  bigint NOT NULL,
    login            text NOT NULL,
    type             text NOT NULL
        CONSTRAINT api_accounts_type_is_known CHECK (type IN ('User', 'Organization')),
    role             text NOT NULL
        CONSTRAINT api_accounts_role_is_known CHECK (role IN ('owner', 'member')),
    PRIMARY KEY (family_id, installation_id)
);

-- WHAT A QUESTION, A CODE SCAN AND A DIARY SENTENCE COST, KEPT AFTER THEIR OWN ROWS GO (2026-12-11, the console's Maliyet;
-- `work_costs.py` says why and writes every row). A question's row goes `ask_store.KEPT_DAYS` after it was asked, a code
-- scan's when a later scan of its repository settles, and a sentence's calls with the change they were about
-- (`diary_store._delete_changes`): the content's retention, right for the content. What the work cost on the account's own key is a
-- record of another kind, so each job leaves one row here — its kind and id, its account and repository, who asked for it,
-- what it cost and on whose key, and when. No question, no answer, no finding, no sentence. A question and a scan write
-- theirs as they end; a sentence's calls are written here as they are deleted, with the change they were about
-- (`change_sha`, `NULL` for the other two kinds), and are read from `summary_calls` until then.
--
-- `ran` says whether the job ran (answered, done, a call that came back with a reply): a job whose key was refused had its
-- key written before it spent anything, and `ran` false with no cost is what tells it from one that ran unpriced.
-- `cost_usd` and `key_owner` are NULLABLE with NO DEFAULT, for `reviews`' rule 3 and `reviews.key_owner`'s two values:
-- a job nobody could price is NULL and never 0, and one that ran on the operator's key, or failed before a client stood on
-- any key, is NULL and never 'operator'. `login` is NULL for a scheduled scan, which nobody asked for.
--
-- ADDITIVE AND SAFE TO ROLL BACK: a new table that no earlier wheel reads or writes. What the questions and scans still
-- there cost is filled in by `work_costs.fill`, which `db.migrate` runs after this file: a data repair, and this file is
-- DDL (`db._REJOIN_OUTCOMES` says why).
CREATE TABLE IF NOT EXISTS work_costs (
    kind             text NOT NULL CONSTRAINT work_costs_kind_is_known CHECK (kind IN ('question', 'scan', 'summary')),
    job_id           bigint NOT NULL,
    installation_id  bigint NOT NULL,
    repository_id    bigint NOT NULL,
    repo             text NOT NULL,
    login            text,
    cost_usd         numeric,
    key_owner        text CONSTRAINT work_costs_key_owner_is_known CHECK (key_owner IS NULL OR key_owner = 'customer'),
    at               timestamptz NOT NULL,
    ran              boolean,
    change_sha       text,
    PRIMARY KEY (kind, job_id)
);
CREATE INDEX IF NOT EXISTS work_costs_by_account ON work_costs (installation_id, at);

-- WHAT BROKE IN THE NEW CONSOLE, AS THE CONSOLE SAID IT (2026-12-11; `crash_reports.py` says what is kept and why). The first
-- crash of the new console reached us as a screenshot; a screen that breaks now tells the server once, and the operator's
-- overview lists it. ONE ROW A KIND OF BREAK — the same screen, error and message, in the same account and build — counted
-- in `times` with the first and last moment seen, so a screen that breaks on every visit is one row and not a flood.
-- NOTHING OF THE PERSON: no login, no address, no identifier of the sign-in; the screen is the console's route pattern
-- (`/a/:id/reviews/:review`) and never the address it was drawn at. `installation_id` is NULL where the reader named no
-- account they read; `build` NULL where the console did not say. ADDITIVE AND SAFE TO ROLL BACK.
CREATE TABLE IF NOT EXISTS console_errors (
    seq              bigserial PRIMARY KEY,
    first_at         timestamptz NOT NULL DEFAULT now(),
    last_at          timestamptz NOT NULL DEFAULT now(),
    times            integer NOT NULL DEFAULT 1,
    installation_id  bigint,
    place            text NOT NULL CONSTRAINT console_errors_place_is_known CHECK (place IN ('page', 'screen')),
    screen           text NOT NULL,
    name             text NOT NULL,
    message          text NOT NULL,
    build            text
);
CREATE UNIQUE INDEX IF NOT EXISTS console_errors_one_a_kind
    ON console_errors ((coalesce(installation_id, 0)), place, screen, name, message, (coalesce(build, '')));
CREATE INDEX IF NOT EXISTS console_errors_by_time ON console_errors (last_at DESC);
