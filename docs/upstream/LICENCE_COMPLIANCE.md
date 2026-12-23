# Licence Compliance Report

Aerora Dynamics Private Limited — DeepTech Outreach Platform
Audit date: **2026-12-17**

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

**Decision required from Aerora:** either delete the directory, or move it
outside the repository. Nothing in it is referenced by the application. None of
the three restricted projects should be adopted without legal review, and the
directive's own Section 3 forbids it.

## 2. Adopted components

| Component | Upstream | Licence | Obligations | Status |
|---|---|---|---|---|
| `src/finance/metrics.py` | `ir-kit` @ `5f1c0b93`, `public/js/metrics.js` | MIT | Retain copyright and permission notice | **Met** |
| `src/ai_engine/skills/fundraising/` | `fundraising-os` @ `5a17f8f0`, `skills/` | MIT | Retain copyright and permission notice | **Met** |
| `src/ai_engine/skills/cfo/` | `crewm8-cfo-skills` @ `c814ff97`, `skills/` | MIT | Retain copyright and permission notice | **Met** |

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

## 3. Cloned but not adopted

Retained licence texts in `licenses/third_party/` for all seven checkouts. No
obligations are currently triggered, because no code from these has shipped.

| Upstream | Licence | Obligations on adoption |
|---|---|---|
| `outreachr` | Apache-2.0 | Retain licence, state modifications, preserve `NOTICE` if present |
| `crawl4ai` | Apache-2.0 | Same as above |
| `vc-fundraising-skill` | MIT | Retain copyright and permission notice |
| `docling` | MIT | Same as above; intended as a pinned dependency, so attribution flows through dependency metadata |

Verified: no AGPL-licensed or commercially restricted component has been copied
into the application.

## 4. Data provenance

No upstream sample data has been imported. Specifically excluded:

- The Outreachr bundled sample investor database — redistribution rights and
  provenance are unverified.
- IR Kit demo financials in `public/js/seed.js` — **not** Aerora's financial
  records and must never be presented as such.
- Any upstream sample credentials, customer records or synthetic investor
  outcomes.

## 5. Outstanding checks

Deferred until the relevant component is actually adopted:

- Transitive dependency licence audit for Docling and Crawl4AI. Both pull large
  dependency trees (Torch, Playwright) that need their own review. Blocked on
  disk capacity; see `docs/IMPLEMENTATION_STATUS.md`.
- Per-file header review of Outreachr before porting any of its TypeScript.
- Enterprise-directory review for `activepieces` if it is ever reconsidered.

## ERPNext, added 2026-12-22

ERPNext is GPL-3.0. It runs unmodified from its published image as its own
service with its own database, and the platform talks to it over its public REST
API. No ERPNext code is copied, linked or imported, and `scripts/setup_erpnext.py`
only calls that API. If ERPNext itself is ever modified or given to others, its
licence terms apply to that copy. This is an engineering reading, not legal advice.

Projects considered and not used are in
[UPSTREAM_REUSE_MATRIX.md](../UPSTREAM_REUSE_MATRIX.md).
