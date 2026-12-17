from diffox.service import diary
from diffox.service.diary import AssociatedPull as P

def test_the_diary_branch_is_the_base_with_the_most_merged_pull_requests():
    assert diary.diary_branch({"dev": 239, "main": 69}, "main") == "dev"      # spec §4.1, this repository

def test_no_merges_or_a_tie_at_the_top_is_the_default_branch():
    assert diary.diary_branch({}, "main") == "main"
    assert diary.diary_branch({"dev": 0}, "main") == "main"           # a zero count is no merge
    assert diary.diary_branch({"dev": 5, "main": 5}, "main") == "main"
    assert diary.diary_branch({"a": 3, "b": 3, "main": 1}, "main") == "main"   # any tie at the top

def test_a_pull_request_from_the_diary_branch_into_the_default_is_a_release():
    def role(b, h, x=False):
        return diary.pull_request_role(base_ref=b, head_ref=h, cross_repository=x, diary="dev", default="main")

    assert role("main", "dev") == "release"
    assert role("main", "hotfix/x") == "change"          # hotfix into the default branch
    assert role("dev", "feat/y") == "change"
    assert role("feat/y", "feat/z") == "ignore"
    assert role("main", "dev", x=True) == "change"       # a fork's `dev` is not our diary branch
    assert diary.pull_request_role(base_ref="main", head_ref="dev", cross_repository=False,
                                   diary="main", default="main") == "change"   # trunk-based: no releases
    assert diary.pull_request_role(base_ref="main", head_ref="dev", cross_repository=False,
                                   diary="dev", default="dev") == "release"    # default IS the work branch (spec §4.1, amended)

def test_a_tracked_branch_is_the_diary_or_the_default():
    kw = dict(diary="dev", default="main")
    assert diary.tracked("dev", **kw) and diary.tracked("main", **kw)
    assert not diary.tracked("feat/x", **kw) and not diary.tracked(None, **kw)       # a tag push names no branch

def test_a_commit_of_a_merged_pull_request_into_any_branch_is_never_a_commit_change():
    def owns(*pulls, on="dev"):
        return diary.belongs_to_a_merged_pull(pulls, diary="dev", default="main", branch=on)

    assert owns(P(12, True, "dev", "feat/a"))
    assert owns(P(13, True, "main", "hotfix/x"), on="main")            # a hotfix PR into the default branch
    assert owns(P(14, True, "feat/a", "feat/b"))                       # ANY branch (spec §4.2, amended after P0 E2)
    assert not owns(P(15, False, "dev", "feat/c"))                     # an open PR does not own the commit
    assert not owns(P(40, True, "main", "dev"))                        # a release owns no commit on the diary branch
    assert owns(P(40, True, "main", "dev"), on="main")                 # ...and all it brings onto the default branch
    assert not diary.belongs_to_a_merged_pull([P(40, True, "main", "dev")], diary="dev", default="dev",
                                              branch="dev")            # the default IS the diary branch
    assert owns(P(41, True, "main", "dev", cross_repository=True))     # a fork's `dev` is not our diary branch
    kw = dict(diary="dev", default="main")
    assert diary.open_pull_into([P(15, False, "dev", "feat/c"), P(9, False, "dev", "feat/d")], **kw) == 9
    assert diary.open_pull_into([P(40, False, "main", "dev")], **kw) is None        # a release is not what a commit waits for
    assert diary.open_pull_into([P(16, False, "feat/a", "feat/b")], **kw) is None   # only a tracked base's PR job folds

def test_a_bot_is_its_suffix_and_a_zero_file_change_is_automatic():
    assert diary.is_bot("dependabot[bot]") and not diary.is_bot("octo-lab")
    assert diary.is_bot(None, "github-actions[bot]")
    assert diary.is_automatic(author_login="ana", author_name=None, files_changed=0)
    assert not diary.is_automatic(author_login="ana", author_name=None, files_changed=None)   # unknown is not zero

def test_areas_are_the_first_meaningful_directory():
    assert diary.area_of("src/diffox/service/handler.py") == "service"      # src/<pkg>/<area>
    assert diary.area_of("src/diffox/cli.py") == "diffox"
    assert diary.area_of("app/models/user.rb") == "models"                  # app/<area>
    assert diary.area_of("eval/fetch.py") == "eval"                         # top level otherwise
    assert diary.area_of("handler.py") == "/"
    assert diary.area_of("docs/blog/x.rst") == "docs" and diary.area_of("README.md") == "docs"
    assert diary.area_of("tests/service/test_x.py") == "tests" and diary.area_of("pkg/a_test.go") == "tests"
    assert diary.area_of(".github/workflows/ci.yml") == "config" and diary.area_of("pyproject.toml") == "config"
    assert diary.areas_of(["src/diffox/service/a.py", "docs/x.rst", "src/diffox/service/b.py"]) == ("service", "docs")

def test_areas_are_ordered_by_path_count_then_first_appearance():
    # a later-appearing area with more paths comes first
    assert diary.areas_of(["docs/a.rst", "eval/a.py", "eval/b.py", "eval/c.py"]) == ("eval", "docs")
    # a tie keeps first appearance, whichever way the names sort
    assert diary.areas_of(["eval/a.py", "docs/a.rst", "lib/x/a.py", "docs/b.rst", "eval/b.py"]) == ("eval", "docs", "x")
    assert diary.areas_of(["zeta/a.py", "alpha/a.py"]) == ("zeta", "alpha")

def test_spec_and_e2e_are_test_directories_only_at_the_top():
    assert diary.path_class("src/diffox/spec/ledger.py") == "code"      # this repository's own package
    assert diary.area_of("src/diffox/spec/ledger.py") == "spec"
    assert diary.path_class("spec/models/user_spec.rb") == "tests"
    assert diary.path_class("e2e/login.spec.ts") == "tests"
    assert diary.path_class("e2e/helpers.ts") == "tests"
    assert diary.path_class("web/e2e/helpers.ts") == "code"
    assert diary.path_class("web/e2e/login.spec.ts") == "tests"          # a basename rule still makes it a test
    assert diary.path_class("src/pkg/tests/a.py") == "tests"             # `tests` stays any-depth

def test_the_kind_without_a_model_call():
    k = diary.fallback_kind
    assert k("feat(console): a timeline", ["src/a.py"]) == "feat"
    assert k("fix(seo): fit 160 characters", ["src/a.py"]) == "fix"
    assert k("docs(spec): the repo diary", ["src/a.py"]) == "docs"            # the prefix wins over paths
    assert k("release: v0.107", ["src/a.py"]) == "other"
    for word in ("Fix", "bug", "Hotfix", "Revert", "DÜZELT", "Düzeltme"):
        assert k(f"{word} the login page", ["src/a.py"]) == "fix", word
    assert k("Bugün yayına alınan sayfa", ["src/a.py"]) == "other"           # "bug" is a word, not a prefix
    assert k("Update the guide", ["docs/a.rst", "README.md"]) == "docs"
    assert k("Tidy", ["tests/test_a.py", "pyproject.toml"]) == "other"
    assert k("Tidy", ["docs/a.rst", "src/a.py"]) == "other"                  # docs AND code is not a docs change
    assert k(None, []) == "other"
    assert diary.change_kind("fix: x", ["a.py"], automatic=True) == "auto"

def test_offsets_and_subjects():
    assert diary.utc_offset_minutes("2026-10-31T15:04:05+03:00") == 180
    assert diary.utc_offset_minutes("2026-10-31T12:04:05Z") == 0
    assert diary.utc_offset_minutes("2026-10-31T12:04:05-04:30") == -270
    assert diary.utc_offset_minutes(None) is None and diary.utc_offset_minutes("garbage") is None
    assert diary.subject_of("feat: a\n\nbody") == "feat: a"
    assert diary.subject_of("x" * 900) == "x" * 500 and diary.subject_of("") is None

def test_paths_are_kept_to_three_hundred():
    assert len(diary.kept_paths(f"f{i}.py" for i in range(450))) == 300
    assert diary.kept_paths(["a", "b", "a"]) == ("a", "b")
