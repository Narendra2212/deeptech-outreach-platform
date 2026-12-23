# Licence Compliance Report

Aerora Dynamics Private Limited — DeepTech Outreach Platform
Audited 2026-12-17, checked against the code on **2026-12-23**. An engineering
reading, not legal advice.

This repository is MIT-licensed (`pyproject.toml`: `license = {text = "MIT"}`).

## 1. Closed action — vendored reference tree

**Resolved:** the directory was deleted and nothing from it was adopted. The
finding is kept for the record.

The working tree contains an untracked directory, `deeptech-outreach-platform-main/`,
holding eight extracted third-party projects (~1.2 GB). It has no nested `.git`
directories, so these are plain source files, not submodules. Committing them
would add their source to this repository directly.

Licences found:

| Project | Licence | Assessment |
|---|---|---|
| `erpnext-develop` | **GPL-3.0** | Strong copyleft. Incompatible with shipping as part of a proprietary platform. |
| `metabase-master` | **AGPL-3.0**, plus Metabase Commercial Licence for `enterprise/` | Network copyleft. `LICENSE.txt` states files outside `enterprise/` are AGPL; files within require a paid commercial licence. |
| `n8n-master` | **Sustainable Use Licence** | Not open source. Restricts commercial use. Files matching `.ee.` / `.ee` require an n8n Enterprise Licence. States that branches other than `master` are not licensed at all. |
| `dify-main` | Apache-2.0 with added conditions | Upstream adds commercial restrictions on multi-tenant resale and branding removal. |
| `activepieces-main` | Apache-2.0 (with enterprise directories) | Permissive core; enterprise paths need separate review. |
| `AgentSDR-main` | MIT | Permissive. |
| `Django-CRM-master` | MIT | Permissive. |
| `openoutreach-main` | MIT | Permissive. |

A prior uncommitted change had **deleted** the `.gitignore` rule excluding this
directory, which would have committed GPL-3.0, AGPL-3.0 and Sustainable
Use Licence source into this MIT repository on the next commit.

**Action taken:** the ignore rule was restored in commit `e33c92e`, with an
inline comment explaining why. No files from this tree have been adopted.


## 2. Adopted components

| Component | Upstream | Licence | Obligations | Status |
|---|---|---|---|---|
| `src/finance/metrics.py` | `ir-kit` @ `5f1c0b93`, `public/js/metrics.js` | MIT | Retain copyright and permission notice | **Met** |
| `src/ai_engine/skills/fundraising/` | `fundraising-os` @ `5a17f8f0`, `skills/` | MIT | Retain copyright and permission notice | **Met** |
| `src/ai_engine/skills/cfo/` | `crewm8-cfo-skills` @ `c814ff97`, `skills/` | MIT | Retain copyright and permission notice | **Met** |
| `src/ai_engine/skills/investor_relations/` | `ir-kit` @ `5f1c0b93` | MIT | Retain copyright and permission notice | **Met** |
| `src/ai_engine/skills/investor_research/`, `src/investors/research/`, `src/investors/enrichment/` | `vc-fundraising-skill` @ `04c37723` | MIT | Retain copyright and permission notice | **Met** |
| `src/investors/pipeline.py`, `src/investors/scoring.py`, `src/outreach/sending.py`, tables in `src/database/models.py` | `outreachr` @ `203b66ad`, ported | Apache-2.0 | Include the licence, state changes, keep any `NOTICE` | **Met** since 2026-12-23, when its `NOTICE` was added to this repository; it had been left out. Origin and change to Python are in each header |

MIT compliance for the two skill packs:

- Each pack carries an `ATTRIBUTION.md` naming the upstream repository, commit
  SHA, retrieval date, copyright holder and licence.
- Full licence texts retained at `licenses/third_party/fundraising-os-LICENSE.txt`
  and `licenses/third_party/crewm8-cfo-skills-LICENSE.txt`.
- Crewm8 skills additionally carry `author`, `maintainer` and `license: MIT` in
  their own frontmatter; that metadata is preserved unmodified.
- Files are byte-identical to upstream, so there are no modifications to
  disclose. `tests/unit/test_skill_registry.py::test_attribution_files_shipped`
  asserts the attribution and licence files remain present, so the notice cannot
  be dropped silently.

MIT compliance for the IR Kit port:

- Copyright holder named in the module docstring: *Copyright (c) 2026 Howie Young*
- Upstream repository, commit SHA and source path recorded in the docstring
- Modifications listed explicitly in the docstring and in `UPSTREAM_COMPONENTS.md`
- Full licence text retained at `licenses/third_party/ir-kit-LICENSE.txt`

MIT does not require modification disclosure. It is recorded anyway, because the
port changes numeric behaviour (binary float to decimal) and future maintainers
need to know the Python results will not match upstream JavaScript bit-for-bit.

## 3. Dependencies used through an adapter

`docling` (MIT) and `crawl4ai` (Apache-2.0) are called as packages. None of their
source is here. Their licence texts are kept in `licenses/third_party/`. Crawl4AI also
asks for a credit wherever it is distributed or used publicly; the root `NOTICE` has it.

Verified: no AGPL-licensed, source-available or commercially restricted code has
been copied into the application.

## 4. Data provenance

No upstream sample data has been imported. Specifically excluded:

- The Outreachr bundled sample investor database — redistribution rights and
  provenance are unverified.
- IR Kit demo financials in `public/js/seed.js` — **not** Aerora's financial
  records and must never be presented as such.
- Any upstream sample credentials, customer records or synthetic investor
  outcomes.

## 5. Outstanding checks

- Licences of what Docling and Crawl4AI themselves depend on, before either is
  installed in production.

## ERPNext, added 2026-12-22

ERPNext is GPL-3.0. It runs unmodified from its published image as its own
service with its own database, and the platform talks to it over its public REST
API. No ERPNext code is copied, linked or imported, and `scripts/setup_erpnext.py`
only calls that API. If ERPNext itself is ever modified or given to others, its
licence terms apply to that copy. This is an engineering reading, not legal advice.

Projects considered and not used are in
[UPSTREAM_REUSE_MATRIX.md](../UPSTREAM_REUSE_MATRIX.md).
