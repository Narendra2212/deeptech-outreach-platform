"""The website blog: what an article must contain, and that only approved text reaches the feed."""

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.content_studio import (
    app as main,
    auth,
    autopilot,
    blog,
    compliance,
    llm,
    publishing,
    social,
)
from src.content_studio.db import one, q
from tests.content_studio.test_social_meta import (  # noqa: F401
    clean,
    make_destination,
    manager,
    migrated,
    user,
)

PROSE = (
    "Steel that is colder than the dew point of the air collects water, even on a dry day, and "
    "paint does not hold on a wet surface. "
)
BODY = (
    "Start with the answer.\n\n## What goes wrong\n\n"
    + PROSE * 12
    + "\n\n```python\nx = [i for i in range(3) if i < 2]  # <b>not html</b>\n```\n\n"
    + "## How to check it\n\n"
    + PROSE * 12
    + "\n\nAerora Dynamics is a startup. Read about [what we are developing](/) next.\n\n"
    + compliance.NOTICE_FULL
)
OPTIONS = {
    "slug": "what-the-dew-point-does",
    "category": "protective-coatings",
    "description": "How water gets under a new coat of paint and the checks that find it.",
    "excerpt": "Steel that feels dry can still be too wet to paint in the early morning.",
    "tags": ["coatings", "steel"],
}
TITLE = "What the dew point does to new paint"


def article(**changes):
    return {**OPTIONS, "title": TITLE, "body": BODY, **changes}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("BLOG_ENABLED", "true")
    monkeypatch.delenv("BLOG_ORG_ID", raising=False)
    social.register()


@pytest.fixture
def owner():
    u = user("blog-owner@aeroradynamics.in", "owner")
    auth.CURRENT_USER.set(u)
    return u


@pytest.fixture
def dest(on, owner):
    return make_destination(
        owner,
        platform="blog",
        external="aeroradynamics.in",
        name="Aerora Dynamics blog",
        secret=None,
    )


def file(creator, dest, title=TITLE, body=BODY, **options):
    item = publishing.create_item(
        org_id=1,
        creator=creator,
        title=title,
        body=body,
        platforms=[],
        destinations=[
            {
                "destination_id": dest["id"],
                "platform": "blog",
                "title": title,
                "body": body,
                "options": {**OPTIONS, **options},
            }
        ],
    )
    return item, one("SELECT * FROM social_platform_targets WHERE item_id = %s", (item["id"],))


def approve_and_publish(creator, dest, **kw):
    item, target = file(creator, dest, **kw)
    assert publishing.approve(item["id"], creator, mode="bulk")["approved"] == ["blog"]
    return publishing.publish_target(target["id"]), target["id"]


class TestRules:
    def test_a_good_article_has_no_problems(self):
        assert blog.problems(article()) == []

    @pytest.mark.parametrize(
        "changes, words",
        [
            ({"slug": "Bad Slug"}, "web address"),
            ({"slug": "category"}, "web address"),
            ({"title": "Short"}, "title has 5"),
            ({"description": "Too short."}, "description has"),
            ({"excerpt": "x" * 401}, "excerpt has 401"),
            ({"title": "A title with a <tag> inside it"}, "not allowed"),
            ({"category": "news"}, "category"),
            ({"tags": []}, "tag"),
            ({"body": BODY.replace("## How to check it", "# How to check it")}, "headings"),
            ({"body": BODY + "\n\n<script>alert(1)</script>"}, "HTML"),
            ({"body": BODY + "\n\n![chart](/x.png)"}, "Images"),
            ({"body": BODY + "\n\nSee [this](https://example.com/x)."}, "https://example.com/x"),
            ({"body": BODY + "\n\nSee https://example.com/y for more."}, "https://example.com/y"),
            ({"body": BODY + "\n\nSee [the app](/app/keys)."}, "/app/keys"),
            ({"body": BODY + "\n\nWrite to someone@example.com."}, "Email"),
            ({"body": BODY + "\n\n```python\nx = 1"}, "not closed"),
            ({"body": BODY + "\u200b"}, "hidden"),
            ({"body": "## One\n\nfew words\n\n## Two\n\n" + compliance.NOTICE_FULL}, "words"),
            ({"body": BODY + "\n\nIt is risk-free."}, "risk-free"),
            (
                {"description": "Guaranteed: " + "how a painter reads the weather, step by step."},
                "Guaranteed",
            ),
            ({"body": BODY.replace(compliance.NOTICE_FULL, "")}, "prototype notice"),
        ],
    )
    def test_what_is_refused(self, changes, words):
        assert any(words in p for p in blog.problems(article(**changes))), blog.problems(
            article(**changes)
        )

    def test_slugify(self):
        assert (
            blog.slugify("Why your bot's fills differ: 3 checks")
            == "why-your-bots-fills-differ-3-checks"
        )
        assert len(blog.slugify("long words " * 20)) <= 70

    def test_linked_pages_carry_no_private_path(self):
        assert not [p for p in blog.LINK_PAGES if p.startswith(("/app", "/admin", "/api"))]


class TestApprovalIsTheOnlyWayIn:
    def test_approved_and_published_reaches_the_feed(self, owner, dest):
        result, _ = approve_and_publish(owner, dest)
        assert result == {"published": "blog", "post_id": OPTIONS["slug"]}
        feed = TestClient(main.app).get("/public/blog-feed.json")
        assert feed.status_code == 200
        assert feed.json() == {"version": 1, "articles": [article()]}

    def test_an_unapproved_article_does_not(self, owner, dest):
        _, target = file(owner, dest)
        assert "refused" in publishing.publish_target(target["id"])
        assert blog.feed()["articles"] == []

    def test_an_article_with_a_problem_cannot_be_approved(self, owner, dest):
        item, _ = file(owner, dest, category="news")
        result = publishing.approve(item["id"], owner, mode="bulk")
        assert result["approved"] == [] and "category" in result["refused"][0]["reason"]

    def test_an_edit_is_checked_again(self, owner, dest):
        item, target = file(owner, dest)
        publishing.approve(item["id"], owner, mode="bulk")
        publishing.edit_target(target["id"], owner, body=BODY + "\n\nThis is guaranteed.")
        result = publishing.approve(item["id"], owner, mode="bulk")
        assert "guaranteed" in result["refused"][0]["reason"]

    def test_the_same_address_or_title_cannot_be_used_twice(self, owner, dest):
        approve_and_publish(owner, dest)
        item, _ = file(owner, dest, body=BODY + "\n\nMore.")
        assert (
            "already" in publishing.approve(item["id"], owner, mode="bulk")["refused"][0]["reason"]
        )

    def test_another_workspace_cannot_publish(self, owner, dest, monkeypatch):
        item, target = file(owner, dest)
        publishing.approve(item["id"], owner, mode="bulk")
        monkeypatch.setenv("BLOG_ORG_ID", "2")
        assert "workspace" in publishing.publish_target(target["id"])["blocked"]
        assert social.PROVIDERS["blog"].verify(dest).status == "disabled"

    def test_switching_it_off_empties_the_feed(self, owner, dest, monkeypatch):
        approve_and_publish(owner, dest)
        monkeypatch.setenv("BLOG_ENABLED", "false")
        assert blog.feed()["articles"] == []

    def test_the_destination_must_name_the_website(self, on, owner):
        verify = social.PROVIDERS["blog"].verify
        assert (
            verify({"org_id": 1, "external_destination_id": "aeroradynamics.in"}).status == "active"
        )
        assert verify({"org_id": 1, "external_destination_id": "example.com"}).status != "active"


class TestReviewPage:
    def test_the_reviewer_sees_and_can_edit_every_public_word(self, owner, dest):
        item, target = file(owner, dest, category="news")
        row = one("SELECT * FROM social_platform_targets WHERE id = %s", (target["id"],))
        card = publishing._target_card(publishing.get_item(item["id"], 1), row, {}, True)
        for text in (
            TITLE,
            OPTIONS["description"],
            OPTIONS["excerpt"],
            "coatings, steel",
            "Choose a category.",
            "blog_slug",
        ):
            assert text in card
        options = blog.options_from_form(row, {"blog_category": "corrosion"}, ["steel"])
        assert options == {**OPTIONS, "category": "corrosion", "tags": ["steel"]}


def reply(**changes):
    return {
        "title": TITLE,
        "body": BODY.replace(compliance.NOTICE_FULL, "").strip(),
        **{k: v for k, v in OPTIONS.items() if k != "slug"},
        **changes,
    }


class TestWriting:
    def test_the_draft_is_publishable(self, on, owner, monkeypatch):
        monkeypatch.setattr(llm, "complete_json", lambda *a, **k: reply())
        d = blog.draft("dew point")
        assert d["options"]["slug"] == "what-the-dew-point-does-to-new-paint"
        assert blog.problems(blog.article_of(d)) == []

    def test_a_refused_version_is_rewritten_with_the_reasons(self, on, owner, monkeypatch):
        prompts, replies = [], [reply(category="news"), reply()]
        monkeypatch.setattr(
            llm, "complete_json", lambda prompt, **k: (prompts.append(prompt), replies.pop(0))[1]
        )
        assert blog.draft("x")["options"]["category"] == "protective-coatings"
        assert "Choose a category." in prompts[1] and "refused" not in prompts[0]

    def test_a_topic_is_used_once(self, on, owner, dest, monkeypatch):
        asked = []
        monkeypatch.setattr(
            llm, "complete_json", lambda prompt, **k: asked.append(prompt) or {"topic": "A new one"}
        )
        plan = one(
            """INSERT INTO autopilot_plans (org_id, name, topics, destination_ids, created_by)
                      VALUES (1,'Blog',%s,%s,%s) RETURNING *""",
            (["First", "Second"], [dest["id"]], owner["id"]),
        )
        item, _ = file(owner, dest)
        assert blog.pick_topic(plan) == "First"
        autopilot._record(plan, "drafted", "", topic="First", item_id=item["id"])
        assert blog.pick_topic(plan) == "Second"
        autopilot._record(plan, "drafted", "", topic="Second", item_id=item["id"])
        assert blog.pick_topic(plan) == "A new one"
        assert TITLE in asked[0]


class TestAutopilot:
    def plan(self, owner, dest, auto):
        return one(
            """INSERT INTO autopilot_plans (org_id, name, topics, destination_ids,
                        auto_approve, enabled, next_due_at, posts_per_week, created_by)
                      VALUES (1,'Blog',%s,%s,%s,true,now(),1,%s) RETURNING *""",
            (["Dew point"], [dest["id"]], auto, owner["id"]),
        )

    @pytest.fixture(autouse=True)
    def model(self, monkeypatch):
        monkeypatch.setenv("AUTOPILOT_ENABLED", "true")
        monkeypatch.setattr(llm, "complete_json", lambda *a, **k: reply())

    def test_an_article_waits_for_a_person(self, owner, dest):
        run = autopilot.run_plan(self.plan(owner, dest, False)["id"])
        target = one("SELECT * FROM social_platform_targets WHERE item_id = %s", (run["item_id"],))
        assert run["status"] == "drafted" and target["status"] in publishing.REVIEWABLE
        assert target["options"]["category"] == "protective-coatings"

    def test_the_owner_can_have_it_approved_automatically(self, owner, dest):
        run = autopilot.run_plan(self.plan(owner, dest, True)["id"])
        target = one("SELECT * FROM social_platform_targets WHERE item_id = %s", (run["item_id"],))
        assert run["status"] == "scheduled", one("SELECT detail FROM autopilot_runs")
        assert publishing.publish_target(target["id"])["published"] == "blog"
        assert len(blog.feed()["articles"]) == 1

    def test_a_flawed_article_is_never_approved_automatically(self, owner, dest, monkeypatch):
        monkeypatch.setattr(llm, "complete_json", lambda *a, **k: reply(category="news"))
        assert autopilot.run_plan(self.plan(owner, dest, True)["id"])["status"] == "drafted"

    def test_news_does_not_become_an_article(self, owner, dest, monkeypatch):
        def refuse(*a):
            raise AssertionError("asked for a news topic")

        monkeypatch.setattr(autopilot, "_pick_topic_with_source", refuse)
        assert autopilot.run_plan(self.plan(owner, dest, False)["id"])["status"] == "drafted"


class TestLiveCheck:
    def check(self, target_id):
        return blog.live_check_job({"payload": {"target_id": target_id}})

    def test_a_live_page_leaves_the_feed(self, owner, dest, monkeypatch):
        _, target_id = approve_and_publish(owner, dest)
        monkeypatch.setattr(blog, "page_is_live", lambda slug: slug == OPTIONS["slug"])
        assert self.check(target_id)["live"] is True
        assert blog.feed()["articles"] == []
        assert self.check(target_id) == {"skipped": target_id}

    def test_a_missing_page_is_reported_once(self, owner, dest, monkeypatch):
        _, target_id = approve_and_publish(owner, dest)
        monkeypatch.setattr(blog, "page_is_live", lambda slug: False)
        late = "SELECT count(*) AS n FROM notifications WHERE kind = 'blog_late'"
        self.check(target_id)
        assert one(late)["n"] == 0
        q("UPDATE social_platform_post_data SET created_at = now() - interval '13 hours'")
        self.check(target_id)
        self.check(target_id)
        assert one(late)["n"] == 1
        assert len(blog.feed()["articles"]) == 1

    def test_the_sweep_waits_and_does_not_repeat(self, owner, dest):
        approve_and_publish(owner, dest)
        assert blog.sweep() == 0
        q("UPDATE social_platform_post_data SET created_at = now() - interval '1 hour'")
        blog.sweep()
        blog.sweep()
        assert one("SELECT count(*) AS n FROM jobs WHERE kind = 'blog_live_check'")["n"] == 1

    @pytest.mark.parametrize(
        "html, live",
        [
            ('<link rel="canonical" href="https://aeroradynamics.in/blog/a-b"/>', True),
            ('<link href="https://aeroradynamics.in/blog/a-b" rel="canonical">', True),
            ('<link rel="canonical" href="https://aeroradynamics.in/"/>', False),
        ],
    )
    def test_a_fallback_page_does_not_count(self, monkeypatch, html, live):
        import io

        monkeypatch.setattr(
            blog.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(html.encode())
        )
        assert blog.page_is_live("a-b") is live


def test_an_article_that_does_not_name_us_needs_no_notice():
    body = BODY.replace(compliance.NOTICE_FULL, "").replace("Aerora Dynamics is a startup. ", "")
    assert blog.problems(article(body=body)) == []


def test_the_facts_claim_nothing_a_prototype_cannot_show():
    facts = json.loads((Path(main.__file__).parent / "data" / "product_facts.json").read_text())
    said = " ".join(facts["capabilities"])
    assert not re.search(r"\d+\s*(%|m2|hours?|metres)|certified|customers|patent", said, re.I)
    assert "prototype" in said.lower() and compliance.own_claims(said, proof="") == []
    assert any("performance" in line for line in facts["do_not_claim"])
