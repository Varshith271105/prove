# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack
TypeScript web app: React interface and a TypeScript API server, with Redis (Memurai on
Windows) for the job queue, caching and live progress. The paper-writing engine stays in
Python and runs as the background worker's subprocess. Chosen by the user.

## Users
Anyone who wants to write a research paper: students, PhD scholars, teachers, faculty and
project teams, targeting conferences and Q1/Q2 journals. Experience ranges from first
paper to seasoned author.

## Product Purpose
Turn rough research notes, results, metrics and figures plus a target venue template into a
formatted, reviewed LaTeX draft with a real bibliography. Success: the user hands over
material once, leaves, and returns to a draft they can check and submit.

## Positioning
A visible multi-agent pipeline (outline, literature, figures, writing, review) that keeps
the venue's template intact, cites only papers verified on Semantic Scholar, and reports
what it could not verify.

## Operating Context
A run takes from several minutes to well over half an hour on free API keys, so it happens
in the background. Users return to check progress, read the PDF, read reviewer feedback and
download the LaTeX project. Runs one at a time because free quotas are shared.

## Capabilities and Constraints
Now: CVPR 2025 and ICLR 2025 templates plus uploaded template folders; idea notes,
experiment log and figures as input; optional figure generation; quick and full modes; peer
review scores, run report, references, outline, PDF and LaTeX download; cancel and resume.
Not built yet: free-form intake of mixed files, plagiarism check, humanising, novelty
scoring, journal requirement lookup, journal suggestions, DOCX output, accounts.
Planned: a shared team server later; leave room for accounts and team history.

## Brand Commitments
Name: Prove, by Team Macrocycles. The user asked for an enterprise-level,
professional, aesthetically beautiful interface with vibrant, varied colour, considered
flow, animation and loading states. It must not look like a Streamlit app.

## Evidence on Hand
The CVPR example inputs in `examples/cvpr_example/`. No testimonials, customers,
benchmarks or acceptance rates exist; do not invent any.

## Product Principles
1. Never make someone sit and wait; progress survives closing the tab.
2. Show what the system is doing and which step it is on.
3. Be honest about what was not verified; review scores are not acceptance predictions.
4. A first-time student and an experienced author both finish the form without a manual.
