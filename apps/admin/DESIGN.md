---
name: Selva Admin
description: The admin panel of Selva Office, a dark slate console with pixel-stepped borders.
colors:
  ground: "#0f172a"
  well: "#020617"
  panel: "#1e293b"
  rule: "#334155"
  step: "#475569"
  ink: "#000000"
  text: "#ffffff"
  text-soft: "#e2e8f0"
  text-muted: "#94a3b8"
  text-faint: "#64748b"
  title: "#818cf8"
  accent: "#6366f1"
  action: "#4f46e5"
  action-deep: "#4338ca"
  shell: "#1e1b4b"
  selection: "#312e81"
  accent-soft: "#a5b4fc"
  accent-pale: "#c7d2fe"
  identifier: "#22d3ee"
  ok: "#34d399"
  ok-soft: "#6ee7b7"
  warn: "#fbbf24"
  warn-soft: "#fcd34d"
  bad: "#f87171"
  bad-soft: "#fca5a5"
typography:
  title:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.4
    letterSpacing: "0.1em"
  headline:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 600
    lineHeight: 1.375
  subhead:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 600
    lineHeight: 1.55
  body:
    fontFamily: "ui-sans-serif, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.625
  label:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace"
    fontSize: "0.75rem"
    fontWeight: 700
    lineHeight: 1.33
    letterSpacing: "0.05em"
  label-micro:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace"
    fontSize: "10px"
    fontWeight: 400
    letterSpacing: "0.05em"
  data:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace"
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.33
  figure:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace"
    fontSize: "1.5rem"
    fontWeight: 700
    lineHeight: 1.33
  code:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.85
rounded:
  none: "0px"
  full: "9999px"
spacing:
  chip-y: "2px"
  chip-x: "8px"
  cell-y: "12px"
  cell-x: "16px"
  gap: "16px"
  panel-x: "20px"
  page-x: "24px"
  page-y: "32px"
components:
  panel:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    rounded: "{rounded.none}"
    padding: "16px 20px"
  button-primary:
    backgroundColor: "{colors.action}"
    textColor: "{colors.text}"
    typography: "{typography.label}"
    rounded: "{rounded.none}"
    padding: "8px 20px"
    height: "40px"
  button-primary-hover:
    backgroundColor: "{colors.accent}"
  button-outline:
    backgroundColor: "transparent"
    textColor: "{colors.text-soft}"
    rounded: "{rounded.none}"
    padding: "4px 12px"
    height: "32px"
  button-outline-hover:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
  input:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    rounded: "{rounded.none}"
    padding: "8px 12px"
  status-chip:
    textColor: "{colors.ok}"
    typography: "{typography.label-micro}"
    rounded: "{rounded.none}"
    padding: "2px 8px"
  status-dot:
    backgroundColor: "{colors.ok}"
    rounded: "{rounded.full}"
    size: "12px"
  evals-bar:
    backgroundColor: "{colors.shell}"
    textColor: "{colors.text}"
    height: "56px"
    padding: "0 24px"
  evals-action:
    backgroundColor: "{colors.action-deep}"
    textColor: "{colors.text}"
    rounded: "{rounded.none}"
    padding: "0 32px"
    height: "52px"
  evals-action-hover:
    backgroundColor: "{colors.action}"
  evals-verdict-button:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ok-soft}"
    rounded: "{rounded.none}"
    height: "52px"
  evals-verdict-button-hover:
    backgroundColor: "{colors.rule}"
  evals-queue-row-selected:
    backgroundColor: "{colors.selection}"
    textColor: "{colors.text}"
    padding: "8px 16px"
    height: "52px"
  evals-seat:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text-soft}"
    rounded: "{rounded.none}"
    padding: "12px 16px"
---

# Design System: Selva Admin

This file records the system as it stands in `apps/admin/src`. All colour values are steps of the
default Tailwind palette (slate, indigo, emerald, amber, red, cyan); the app defines no custom
properties and no theme colours of its own. Where the pages disagree with each other, the section
says so under **Drift** and does not pick a winner. Parts marked **Evals only** exist in
`src/app/evals` and `src/components/evals` and nowhere else.

## Overview

**Creative North Star: "The 16-bit Back Office"**

Selva Admin is the plain working room behind an office drawn as a 16-bit game. It keeps one trace
of that world, the stepped border made of hard rings with no blur, and is otherwise a quiet dark
console: a slate ground, slightly lighter slate panels, uppercase monospace titles in indigo, and
status told in emerald, amber and red.

Density is moderate. Pages are a title, one line of description, then tables, lists or a small grid
of panels. Nothing is rounded except status dots, nothing casts a soft shadow, and colour is
reserved for the title, the current selection, links to act on, and status.

**Key Characteristics:**
- Dark only: slate ground, slate panels, near-black wells for code and raw data.
- Square corners and hard edges; depth comes from stacked rings, never from blur.
- Monospace for titles, labels, identifiers and counts; sans for text read at length.
- Indigo is the one accent; emerald, amber and red carry status and nothing else.
- Uppercase is for short titles and labels only, always tracked.

## Colors

A cool slate neutral scale with one indigo accent and a three-colour status set.

### Primary
- **Title Indigo** (`title`): page titles, and the hover colour of back links and navigation card
  titles.
- **Action Indigo** (`action`): the ground of the primary button; `accent` is its hover and the
  outer ring of the accent border.
- **Deep Action Indigo** (`action-deep`): **Evals only.** The ground of the main action there
  ("Next case", "Review the queue"), with `action` as hover. Also the text selection ground.
- **Shell Indigo** (`shell`): **Evals only.** The ground of the top bar and of the person's seat
  once a ruling exists.
- **Selection Indigo** (`selection`): **Evals only.** The current row of the queue, at 70% opacity.
- **Soft Indigo** (`accent-soft`, `accent-pale`): **Evals only.** Focus ring, text caret, filled
  cells of the ruled meter, the seat tag on a quoted line (`accent-soft`); secondary text on
  indigo grounds and in-text links (`accent-pale`).

### Secondary
- **Identifier Cyan** (`identifier`): identifiers and hashes in the evidence ledger, the agent
  count on the dashboard, and the "synced / healthy" status tone in the ledger.

### Tertiary
- **Emerald** (`ok`, `ok-soft`): passed, healthy, complete, the verdict "Tests it".
- **Amber** (`warn`, `warn-soft`): pending, skipped, unsaved, needs attention, the verdict "Partly".
- **Red** (`bad`, `bad-soft`): failed, unhealthy, errors, the verdict "Does not".

The incumbent pages use the 400 step for status text (`ok`, `warn`, `bad`); Evals uses the 300 step
(`ok-soft`, `warn-soft`, `bad-soft`). Tinted status grounds are the 950 step of the same hue at
30% (ledger) or 50% (Evals), with a border of the 500 step at 40% or 50%.

### Neutral
- **Slate Ground** (`ground`): the page.
- **Slate Panel** (`panel`): panels, cards, inputs, table header rows, hovered rows. Some panels use
  it at 50% opacity.
- **Well** (`well`): code, raw JSON, the artefact reader, the note field; at 50% the queue rail.
- **Rule** (`rule`) and one step darker for row dividers: 1px lines inside panels and tables.
- **Step** (`step`): the outer ring of the stepped border; 1px borders of form fields.
- **Ink** (`ink`): the inner ring of the stepped border; in Evals, 2px structural rules between the
  bar, the rail, the workspace and the ruling bar.
- **Text** (`text`), **Soft Text** (`text-soft`), **Muted Text** (`text-muted`): primary, secondary
  and tertiary text.
- **Faint Text** (`text-faint`): descriptions, micro labels and loading lines on the incumbent
  pages. Evals does not use it; it sets the same roles in `text-muted` or lighter.

### Named Rules
**The Status-Only Rule.** Emerald, amber and red mean a state. They are never used as decoration,
and a status is never shown by its colour alone: it always carries a word.

## Typography

**Display Font:** the monospace role (Tailwind `font-mono`; no face is pinned, so it resolves to the
platform's monospace)
**Body Font:** the sans role (Tailwind `font-sans`; resolves to the platform's UI sans)
**Label/Mono Font:** the same monospace role

**Character:** a terminal voice for names, labels and numbers, and a neutral sans for anything a
person reads as sentences.

### Hierarchy
- **Title** (mono, 700, 1.25rem, uppercase, 0.1em tracking, Title Indigo): the page `h1`. In Evals
  the same style at 0.875rem in white sits in the top bar.
- **Headline** (sans, 600, 1.25rem rising to 1.5rem from 640px, leading 1.375, balanced wrap, max
  52ch): **Evals only.** The claim under review, the largest text of that workspace.
- **Subhead** (sans, 600, 1.125rem): **Evals only.** Section headings of the result page and the
  lead line of empty states.
- **Body** (sans, 400, 0.875rem, leading 1.625, max 65 to 70ch): prose. The incumbent pages set
  their one-line descriptions in mono at the same size instead.
- **Label** (mono, 700, 0.75rem, uppercase, 0.05em tracking): panel and section headings, table
  column heads, button text.
- **Micro label** (mono, 10px, uppercase, 0.05em tracking): stat captions, definition terms, status
  chips on the incumbent pages. Evals does not go below 11px.
- **Data** (mono, 400, 0.75rem; `tabular-nums` in Evals): identifiers, counts, timestamps.
- **Figure** (mono, 700, 1.5rem): the number on a dashboard stat panel.
- **Code** (mono, 13px, 24px line): **Evals only.** The artefact reader. The ledger's raw JSON
  block uses 11px with relaxed leading.

### Named Rules
**The Two Voices Rule.** Mono names things and counts things; sans explains things. A sentence a
person must read through is set in sans.

## Layout

Incumbent pages are a single full-width column on the ground with 24px side and 32px top and bottom
padding: a back link, the title, a one-line description, then content. Content is a table, a list,
or a grid of panels with 16px gaps that goes from one column to two at 640px and three or four at
1024px. The evidence ledger is a list beside a detail pane (flexible column plus 360 to 480px) from
1024px.

Recurring measures: 16px by 12px for table cells and list rows; 20px by 16px inside panels; 16px
between panels; 2px by 8px inside chips.

**Evals only.** The area has its own shell: one 56px bar across the top holding the product name,
the area name, the page title, the run label and the page's own controls, so there is no second bar
and no back-link row. The list and result pages centre a column of at most 64rem under it. The
review page fills the viewport from 1024px: a 288px queue rail, then a workspace of claim, three
seats in one row, the artefact reader taking the remaining height, and a ruling bar docked at the
bottom. Below 1024px the queue and the case are separate screens, the seats stack, and the ruling
bar sticks to the bottom edge with safe-area padding. Touch targets there are at least 44px high,
52px for queue rows and ruling buttons. Long code lines wrap under their own indent; the page never
scrolls sideways.

## Elevation & Depth

Flat. There is no blurred shadow in the admin world. Depth is tonal (well, ground, panel) and the
one raised treatment is the stepped border, drawn with stacked hard rings outside the box, so a
bordered element needs about 4px of clear space around it.

### Shadow Vocabulary
- **Stepped border** (`box-shadow: 0 0 0 2px #000, 0 0 0 4px #475569, inset 0 0 0 1px rgba(255,255,255,0.08)`):
  panels, cards, inputs, error banners, seats, verdict buttons.
- **Stepped border, accent** (`box-shadow: 0 0 0 2px #000, 0 0 0 4px #6366f1, inset 0 0 0 1px rgba(255,255,255,0.1)`):
  hover of dashboard navigation cards; in Evals, the resting border of the main action.
- **Button ring** (`box-shadow: 0 0 0 2px #000, inset 0 0 0 1px rgba(255,255,255,0.15)`): the shared
  button from `packages/ui`. Its approve and deny variants add a 4px outer ring in emerald or red.

### Named Rules
**The Hard Edge Rule.** Every ring is solid and unblurred. Nothing glows and nothing floats.

## Shapes

Square corners throughout (0 radius). The round forms are functional: the 12px status dot, and in
Evals the three verdict marks. Lines are 1px slate inside panels and tables, and 2px black in the
stepped border and, in Evals, between the regions of the shell. Meters are flat rectangular bars
with no rounding; the Evals ruled meter is a row of 6px by 10px cells with 2px gaps, one cell a
case up to 40 cases, and a plain 128px bar beyond that.

## Components

### Buttons
- **Shared button** (`packages/ui`, used on agents, permissions, billing): mono, bold, uppercase,
  tracked; square; the button ring; moves down 2px while pressed over 100ms; a 2px focus ring in a
  lighter step of its own colour, offset 2px. Variants: default (Action Indigo), destructive (red),
  outline (transparent, 2px slate border), ghost (no ring), approve (emerald with outer ring), deny.
  Sizes 24, 32, 40 and 48px high. Disabled is 50% opacity.
- **Evals action** (**Evals only**): Deep Action Indigo with the accent stepped border, sans bold
  sentence-case text, at least 48 to 52px high, hover one step lighter.
- **Evals verdict buttons** (**Evals only**): three equal buttons on Slate Panel with the stepped
  border, each showing its key (1, 2, 3) in a small bordered cap from 640px, the verdict mark, and
  the verdict word in the verdict colour. Hover lifts the ground one slate step.
- **Pressed state in Evals**: the element moves down 2px in two steps over 80ms; removed under
  reduced motion.

### Chips
- **Status chip**: square, 1px border, mono, tinted ground of its own hue. Ledger: 10px uppercase.
  Evals: 11 to 12px bold, sentence case.
- **Role tag** (agents table): solid 800-step ground with 200-step text in one of six hues, 10px
  bold uppercase, no border.
- **Verdict chip** (**Evals only**): a status chip that leads with the verdict mark.

### Cards / Containers
- **Corner Style:** square.
- **Background:** Slate Panel, solid or at 50%.
- **Shadow Strategy:** the stepped border.
- **Border:** none besides the rings; inner header rows are split off with a 1px rule.
- **Internal Padding:** 16px by 20px; lists inside a panel use 12px by 16px rows.

### Inputs / Fields
- **Style:** square, Slate Panel ground, mono text. Ledger filter: the stepped border. Agent forms:
  a 1px Step border that turns indigo on focus. Evals note field: Well ground, 1px slate border,
  sans text, Soft Indigo caret.
- **Focus:** see Drift; Evals draws a 2px Soft Indigo outline offset 2px on every focusable element.

### Navigation
- **Incumbent:** the dashboard is the hub, a grid of bordered cards (label in the Label style, one
  line of description) whose border turns accent and whose title turns Title Indigo on hover. Inner
  pages carry one small mono back link above the title.
- **Evals only:** the one bar described under Layout. Below 1024px a page with a parent shows a
  back link with a drawn chevron in place of the product name.

### Tables
Mono, full width, column heads in the Micro label or Label style above a 1px rule, 12px by 16px
cells, rows divided by a 1px line one step darker, row hover a faint panel tint. Evals result
tables use a Slate Panel header row and 2px black rules between groups, and become stacked lists
below 640px.

### Feedback
- **Error banner:** red-tinted ground (red 900 at 30%), red text, mono, 12px by 16px. Evals instead
  states errors as a sentence in pale red or amber with an underlined retry link.
- **Loading:** incumbent pages show a centred pulsing mono line. Evals shows still Slate Panel
  blocks in the shape of the content, with no animation.
- **Empty:** a centred mono line in the incumbent pages; in Evals a Subhead sentence, one line of
  body text, and where there is a next step, the action.

### Verdict trio (Evals only)
Three verdicts, each a drawn mark, a word and a colour: a full disc in emerald ("Tests it"), a half
disc in amber ("Partly"), a ring in red ("Does not"). The mark is a 12-unit SVG circle with a 1.5
stroke in the current text colour, drawn at 10, 12 or 14px. It appears in chips, the ruling
buttons, table heads and the result bars' legends.

### Bench and seats (Evals only)
A row of three bordered seats (two judges and the person), each with a Label heading, a verdict
chip and a right-aligned mono name line. Names read "name hidden" in Muted Text until a ruling
exists, then show in Pale Indigo. On a ruling made in the current visit, each seat unfolds from its
top edge in four steps over 200ms, the second and third seats delayed by 50 and 100ms. It never
plays on load and is removed under reduced motion.

### Artefact reader (Evals only)
A Well-coloured block with a mono caption strip (kind, line count, and the quoted lines as jump
links), then one row a line: a right-aligned line number gutter (56px, 76px from 640px) and the
code. A quoted line takes the Slate Panel ground, white text, and a small Soft Indigo tag with the
seat letters. Thin scrollbars in Step on a dark track.

### Scoped base styles (Evals only)
`evals.css`, loaded by the Evals layout and scoped to `.evals`: text selection (Deep Action Indigo
ground, white text), the focus outline, the caret colour, thin scrollbars, 1px underlines offset
3px on text links, the seat unfold and the pressed step.

### Drift
Recorded as found; not repaired here.
- **Sign-in page** stands apart from the rest: a gray scale and a blue action instead of slate and
  indigo, rounded corners (8px and 16px), a blurred shadow, and a sans title.
- **Panels:** dashboard, ledger and Evals use the stepped border; health and billing use a 1px Rule
  border on a 50% panel ground.
- **Error banners** carry the stepped border on the dashboard, agents, permissions and ledger, and
  none on health, billing and the agent form.
- **Primary action:** three forms exist: the shared button (button ring), a hand-built indigo
  button with the stepped border in the ledger, and the Evals action (accent stepped border, one
  step deeper).
- **Fields:** stepped border in the ledger, 1px border elsewhere.
- **Focus:** no app-wide focus style. The shared button has a ring; agent form fields remove the
  outline and shift the border; the ledger filter has no focus rule of its own; Evals has its
  scoped outline.
- **Title size:** 1.5rem on the dashboard, 1.25rem on every other page, 1.125rem on the error screen.
- **Radius:** a 4px radius appears on one ledger tag and on the error screen's button; everything
  else is square.
- **Secondary text:** Faint Text and one step darker on the incumbent pages; Muted Text and lighter
  in Evals.
- **Status steps:** 400-step text with 40%/30% tints in the ledger; 300-step text with 50%/50%
  tints in Evals. Agent status text uses a gray and a blue from outside the slate and indigo scales.
- **Meters:** 8px high on the ground colour on the dashboard, 12px high on Rule in billing, with
  different thresholds and fill colours; the billing figures are set in sans, the dashboard's in
  mono.
- **Motion:** incumbent pages use default eased transitions and a pulse; Evals uses stepped
  transitions only.
- **Fonts:** the root layout loads Inter into a CSS variable that no style reads, and the Tailwind
  config declares a pixel face that no admin page uses. Both text roles render in platform faces.

## Do's and Don'ts

### Do:
- **Do** build on the slate ground with slate panels and square corners.
- **Do** use the stepped border for raised panels, and leave 4px of clear space around it.
- **Do** set titles and labels in uppercase tracked mono, and sentences in sans.
- **Do** give every status a word next to its colour; in Evals, the drawn mark as well.
- **Do** keep indigo for the title, the current selection and the action.
- **Do** keep additions marked "Evals only" inside that area until another page adopts them.

### Don't:
- **Don't** add blurred shadows or glows; depth is rings and tone.
- **Don't** round corners; the status dot and the verdict marks are the only round forms.
- **Don't** use emerald, amber or red for anything but a state.
- **Don't** set running prose in uppercase or in mono.
- **Don't** take the sign-in page's gray and blue look as the system; it is recorded as drift.
