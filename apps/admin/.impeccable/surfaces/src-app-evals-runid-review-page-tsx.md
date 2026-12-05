---
version: 1
slug: "src-app-evals-runid-review-page-tsx"
primary_target: "src/app/evals/[runId]/review/page.tsx"
related_targets: ["src/app/evals/page.tsx","src/app/evals/[runId]/result/page.tsx"]
---

# Evals: review, result and the list of runs

Scope: `apps/admin/src/app/evals/**` and `apps/admin/src/components/evals/**`. Visitor mode: Operate.

- **Audience and job:** the tenant's operator, after a run has been judged, rules on the cases the
  two judges disagree about and on an audit sample of those they agree about. Laptop sittings and
  phone gaps count equally.
- **Task:** read the claim, read the artefact, compare two anonymous opinions, rule with one act.
- **Content:** the property in plain words, the stored answer with line numbers, two verdicts with
  the line each quotes and what each finds missing, the person's ruling and note.
- **Constraints:** blind until ruled (the API withholds names; the page never guesses them); answer
  text never goes to analytics; no new dependency; the other admin pages and global styles stay as
  they are.
- **Memorable moment:** the reveal after a ruling.
- **Unresolved:** a second language; a link from the office; a drawer for the queue at tablet width
  (the queue and the case are separate screens below the laptop breakpoint for now).

## Direction contract

THESIS: The whole queue stays in sight beside one open case, and the artefact, not the opinions,
owns the room. It refuses the dashboard of stat cards and the one-case wizard that hides what is left.

OWN-WORLD: Selva Admin as built: slate-900 ground, slate-800 panels with the stepped black-and-slate
border, monospace uppercase tracked titles in indigo-400, plain sans for text read at length,
monospace for code and counts. Indigo tints the shell bar and the current selection. Three verdicts,
each a drawn mark (full disc, half disc, ring), a word and a colour: emerald, amber, red.

STORY: The operator sees what is owed, opens a case, reads the claim and the artefact with the
quoted lines marked, rules with one key, and learns which judge and which model were behind it.

FIRST VIEWPORT: Laptop: a 56px indigo-tinted bar (title, path, ruled count with a meter); a 288px
rail with two groups and their counts; the workspace: the claim at the largest size, the bench of
three seats in one row, the artefact filling the remaining height, the ruling bar docked at the
bottom with three equal buttons carrying their key. Phone: the queue is the first screen; a case
opens over it with the ruling bar in thumb reach.

FORM: Queue and bench, third of seven on the ordered list; seed:73e0a5b3b72abbc2. Signature
interaction: on a ruling the two judge seats and the person's seat unfold in four steps over 200 ms
to show names. Motion grammar: stepped transitions only, never on load, none with reduced motion.

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
