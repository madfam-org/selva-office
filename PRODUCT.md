# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **The operator of a Selva tenant** (confirmed in interview, 2026-12-05): one person who owns the
  outcome of the agents' work and rules on what the machines cannot settle. They work at a laptop
  in focused sittings and on a phone in short gaps, and both count equally.
- **The Tactician** (from `PRD.md`, not re-confirmed): the same person inside the 2D office,
  drafting agents and approving their actions at review stations.

## Product Purpose

Selva Office is an agent and inference platform: it runs AI agents and model calls for a business,
under spending grants, and brings the decisions that need a person to that person. Success is work
that can be trusted without being re-read: every side-effectful action is approved or policy-bound,
and every quality claim about an agent or a model rests on a recorded evaluation.

## Positioning

The person stays the ruler and the product does the legwork. Where two machines disagree, Selva
brings the case, the evidence and both opinions to a person, and records the ruling as data the
next evaluation is measured against.

## Operating Context

- Three web surfaces share one sign-in: the office (a game-like 2D world, `apps/office-ui`), the
  admin panel (`apps/admin`), and the API behind them (`apps/nexus-api`).
- Evaluations run in the workers under a provider grant. Answers and verdicts stay in Selva's
  database and are shown only to signed-in people with the role for it.
- Work arrives in batches: an evaluation finishes and leaves tens to a few hundred cases, a
  minority of which need a person.

## Capabilities and Constraints

- Confirmed (interview, 2026-12-05): a review surface for evaluations is a proper application in
  this product, not a local script.
- Confirmed: while a person rules on a case, the surface hides which model produced the answer
  and which judge gave which verdict. Names appear after the ruling and in results.
- Confirmed: the review surface must work equally well on a laptop and on a phone.
- From the repository: sign-in and roles come from the identity provider through
  `packages/permissions`; the admin panel reaches the API through its own proxy route.
- Evaluated answers can describe weaknesses of real systems. They never leave the service: no
  export to a public place, no third-party analytics on their content.
- Undecided: which role may rule, whether more than one person ever rules on the same case, and
  whether the office (the game world) links to the review surface.

## Brand Commitments

- The name Selva Office, and the office's 16-bit game world (`PRD.md`).
- The admin panel's existing look: a dark slate ground, pixel-stepped borders, monospace
  uppercase titles in indigo, and a plain sans for everything read at length
  (`apps/admin/src/app`).

## Evidence on Hand

- Real evaluation runs exist in the product's database, with answers, per-call usage and failures.
- No testimonials, customers, benchmarks or prices are on hand; none may be invented.

## Product Principles

1. A person rules; the product never rules for them and never hides that a ruling is owed.
2. Blind first: a judgement is made on the work, and names are shown only afterwards.
3. Every count names what was read. Nothing read is never shown as zero or as a pass.
4. Private work stays inside the service.
5. One sitting or five minutes on a phone: both are first-class.

## Accessibility & Inclusion

- Everything can be done from the keyboard and by touch; no action depends on a gamepad or hover.
- Code and long answers must be readable on a phone without sideways scrolling of the page.
- Verdicts are never told apart by colour alone.
