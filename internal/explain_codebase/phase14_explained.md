# Phase 14 — Evaluation and Delivery, Explained Simply

This is the last phase of CloudDesk. Phases 1 to 13 built the product. Phase
14 does two things: it **proves the product is good enough**, and it
**packages the product so someone else can run it**.

Think of it like this. Phases 1–13 built a car and drove it around the
garage. Phase 14 is the moment we: (1) took it on a proper test track and
measured it against a checklist, and (2) packed it into crates with clear
labels so anyone can take delivery.

---

## Part 1 — The test track: the evaluation suite (P14-1)

### The problem

The AI in CloudDesk reads tickets, guesses what kind of problem they are,
looks up help articles, writes a reply, and sometimes asks a human before
doing anything that costs money. How do we know it is doing a good job?

We cannot ask the AI "are you good?" and believe the answer. So we built a
test track: 13 example tickets with the **correct** answer written down in
advance, by a human, before the AI ever sees them. The suite replays all 13
tickets through the system and checks the answers.

### The five measurements

We measure five things, each with a pass mark:

| Measurement | What it means in plain words | Pass mark |
|---|---|---|
| Classification | Did it put the ticket in the right box (billing, login, security...)? | 80 out of 100 |
| Hit rate @3 | Is the right help article in the top 3 results it found? | 75 out of 100 |
| Escalation correctness | Did it hand the dangerous ones to a human team, and not the safe ones? | 90 out of 100 |
| Citation rate | Does the reply point at the help articles it used? | 90 out of 100 |
| Grounding rate | Is the reply based on real articles, or made up? | 90 out of 100 |

If any measurement falls below its pass mark, the test **fails** and the
build stops. The pass mark is not a suggestion — it is a gate.

### What the test track found

Running it the first time, the system scored perfectly on finding articles
and citing them — but it only got 10 of 13 tickets into the right box. Two
real mistakes:

1. A customer complaining about an **unauthorised charge** was labelled
   "security" instead of "billing". The system saw the word "unauthorised"
   and panicked. We taught it: "unauthorised *access*" is security, but
   "unauthorised *charge*" is money.
2. A ticket about **files that had disappeared** was labelled "other"
   instead of "workspace problem". We added the missing keywords.

That is exactly what a test track is for. We fixed the two mistakes in the
rules, and the suite now passes all 13 cases.

### One important honesty note

The tests run **offline**, with a pretend AI that always gives the same
safe answer. That is deliberate: a test must give the same result every
time, so it can catch a real change. The measurements prove the *rules and
the plumbing* are right. They do not prove a real AI model is right — that
needs a live model and a bigger, human-graded set, and we say so plainly.

---

## Part 2 — The crates: packaging for delivery (P14-2, P14-3)

### Docker, in one sentence

Docker is a way to pack an application together with everything it needs —
its programs, its settings — into one sealed box called a **container**.
The box runs the same on any computer, because it carries its own tools
instead of borrowing the computer's.

### Two boxes (P14-2)

1. **Backend box** — the brain: the server, the rules, the AI workflow,
   the database. It starts as a plain Python box, we install only the
   programs it needs, then we throw away the installation tools and keep
   only what runs. The box runs as a normal user, **not as the boss
   (root)**, because a mistake inside the box should not be able to take
   over the whole computer.
2. **Frontend box** — the screen. The web pages are pre-built once, and the
   box only serves those finished pages. Again: normal user, not root.

Each box has a **health check**: a little knock on the door every 30
seconds ("Are you alive?") so a broken box can be spotted and restarted.

### One delivery note for both boxes (P14-3)

`docker-compose.yml` is a single file that says: "start the backend box,
the frontend box, and a memory box (Redis), wire them together on a
private network, and don't start the frontend until the backend answers
'healthy'." One command — `docker compose up` — and the whole system is
running. The data (tickets, history) survives restarts because it sits on
a named storage volume, not inside a box that gets thrown away.

### Paperwork for the real world (P14-4)

For real cloud deployment (AWS, Azure, Google Cloud) we wrote **scaffolds**:
starter documents that show the shape of a real deployment, with every
number marked "PLACEHOLDER". We also wrote the automatic checks that run
on every code change: run the tests, scan for leaked passwords, build both
boxes, and check the cloud documents are well-formed.

We are honest about the limits: **nothing has been deployed to a real cloud
yet.** The scaffolds are ready to be filled in, but no cloud account is
connected. Claiming otherwise would be a lie, and the documents say so.

### Guardrails for the paperwork (P14-5)

A set of tests checks the delivery files themselves: both boxes run as
non-root, both have health checks, the compose file starts all three
services in the right order, and no real password or secret file is ever
committed to the code repository. If someone edits a delivery file wrongly,
the tests catch it before it ships.

---

## What Phase 14 proves — and what it does not

**Proves:** the rules and the plumbing score above the bar on the 13-case
test track; the whole system can be started with one command; the delivery
files follow the safety rules.

**Does not prove:** that a real AI model is accurate (only the offline
pretend model was tested), or that a cloud deployment works (scaffolds
only, nothing applied).

That honesty is part of the design. A system that says what it has and has
not proven is safer than one that pretends.
