# Phase 8 — Memory, Explained

*For an interview audience. No code knowledge needed — every idea here is explained in plain words.*

---

## 1. The one-minute story

CloudDesk is a help-desk product. When a customer reports a problem, our platform reads the
ticket, investigates it, and writes a reply for a human support agent to approve.

Here is the problem Phase 8 solves. Imagine a customer calls for the **third** time about the
same broken login. If our system treats that as a brand-new conversation, the agent has to read
everything from scratch, the AI guesses again, and the customer has to repeat themselves. That
feels terrible, and it wastes the most expensive resource we have: human attention.

Phase 8 gave the platform a **memory**. Three pieces:

| Piece | Nickname | What it is |
|---|---|---|
| P8-1 · Short-term memory | *The whiteboard* | Notes from **this** ticket, erased on its own after a day |
| P8-2 · Long-term memory | *The filing cabinet* | Notes about **this customer**, kept for years |
| P8-3 · The memory service | *The librarian* | One door in and one door out, so nobody rummages in the shelves themselves |

The design principle behind all three: **remembering must never be able to break a ticket.**
If the whiteboard is smudged or the filing cabinet is locked, the system still answers — it just
answers with less history.

---

## 2. P8-1 — Short-term memory (the whiteboard)

### The problem
While a ticket is being worked on, the system needs to remember a few things: what the customer
has already said in this conversation, what step the automated workflow has reached, and — if it
already looked something up once — not look it up again 30 seconds later.

None of that matters forever. A ticket gets resolved, the conversation ends, and that scratch
notes are worth nothing. Keeping them permanently would be like a shop keeping every
"where's the milk?" scribble on the counter for ten years.

### What we built
A small module (`memory/short_term.py`) that stores exactly three kinds of scratch note in a
**fast in-memory data store called Redis** — think of it as a very quick bulletin board that
sits next to the application, not in the permanent records room.

1. **The conversation** for one ticket — every message, in order.
2. **The workflow state** — where this particular ticket's automated journey has got to.
3. **A search cache** — "you already looked up this phrase, here's the answer you got."

### The part that matters: everything expires
Every note on the whiteboard has a **fuse** attached when it's written:

- Conversation and workflow notes: they wipe themselves after **24 hours**.
- Cache notes: they wipe themselves after **300 seconds** (five minutes).

That's not a cleanup chore we run at night. The store does it by itself, the moment a note
passes its fuse date. This gives us two things for free: the whiteboard never grows without
limit, and — importantly — nothing sensitive is sitting around longer than it needs to be.

The search cache is the cheapest win in the whole phase. If five customers report the same
"upload failed" problem in an afternoon, the expensive knowledge lookup runs **once**, and the
other four are served instantly from the cache — and the system reports that honestly, with a
timing of zero, instead of pretending it did the work again.

### The safety rule
This module is **not allowed to fail a ticket.** If Redis is down, or a note has been corrupted
somehow, the code notices, quietly throws the bad note away, and says "no memory of that" —
then the workflow carries on. A missing memory makes the answer thinner. It never makes it wrong,
and it never stops the reply from being written.

We deliberately deleted the bad note instead of keeping it, because a corrupt note is worse than
an empty one: it would be read again and again forever.

---

## 3. P8-2 — Long-term memory (the filing cabinet)

### The problem
Some things about a customer genuinely *do* matter forever. "This customer's SSO keeps failing
because their identity provider's certificate expired" is the kind of note that turns the third
call into a thirty-second conversation. That has to be stored in the **permanent database**, not
the whiteboard.

But a permanent store is also a dangerous one. We asked two questions before writing anything.

### Question one: is this note safe to keep?
Customers paste secrets into tickets. All the time. A well-meaning customer writes "here's my
card, 4111 1111 1111 1111, and my password is…" — and if we store that note, we have just turned
a support ticket into a security incident, and we will be storing that secret forever.

So every note passes through a **scrub** before it is filed — the same secret-removal guard we
built in Phase 7. Card numbers, API keys, password assignments and connection strings are
replaced with the word `[REDACTED]`. If a note turns out to have been *nothing but* a secret,
we keep the marker and throw away the value. The note still says "something sensitive was here";
the secret itself is gone.

We also cap how much text can be stored in one note, so nobody can use memory as a filing
service for a whole ticket body.

### Question two: do we already know this?
If a customer's ticket runs twice — which happens constantly, because a human has to approve
things — the same three notes would be written twice, then three times, then four. Within a
month the filing cabinet is full of the same sentence and recall becomes useless.

So before writing, we check whether **this customer already has a note saying this**. The check
forgives small differences — extra spaces, capital letters — but treats genuinely different
wording as new information. And the check is per customer, so two different customers can
legitimately have the identical problem recorded twice.

### What actually gets filed
One completed ticket produces **three** notes, in a fixed shape:

1. **The past issue** — one line about what was wrong.
2. **The troubleshooting** — only the **first three** steps that were tried. Not all of them.
   Three is enough to recognise the approach next time, and it keeps the note readable.
3. **The resolution** — what finally fixed it.

### The boundary we refuse to cross
A note is **always** filed under exactly one customer, and recall is **always** filtered by that
customer. This is not a nice-to-have — it is the difference between a helpful system and a
privacy breach. If one customer's notes could ever appear while serving another, we would be
handing over private data for free. Our tests check this from both directions: a note written for
customer A never comes back when customer B is served, and the same text for two customers stays
two separate notes.

Recall also has a hard ceiling: **at most ten notes**, newest first. Even if a customer has a
thousand notes, we hand over ten. That keeps the AI's prompt small and fast, and it keeps us from
flooding the model with history.

---

## 4. P8-3 — The memory service (the librarian)

### The problem
At this point we have two very different storage systems. One is fast, forgetful and lives in
Redis. The other is permanent and lives in the database. If the automated workflow were allowed
to talk to both directly, every step of the workflow would have to know: which shelf, which
order to read them in, and that a write must be scrubbed first. That is a lot of knowledge to
put in the wrong place — and the more places that know it, the more ways to get it wrong.

### What we built
One small module with **exactly two doors** (`memory/memory_service.py`):

- **Door in — "recall".** Before investigating a ticket, the workflow asks for everything known
  about this customer: their past notes, plus what has been said so far in this conversation. One
  call, one answer.
- **Door out — "record".** After a ticket is finished, the workflow hands over what happened, and
  the service files the scrubbed, de-duplicated notes — then **erases the whiteboard** for that
  ticket, because the information is now permanent and the scratch copy has nothing left to do.

The workflow never learns that two storage tiers exist. That is the whole point. It asks, and it
gets an answer.

### Read gently, write honestly
The two doors behave differently on purpose.

**Recall is gentle.** It returns whatever it can get and *never raises an error*. If the
database is unreachable, the answer is "no history" — and the ticket is still investigated, still
answered. The service also reports *which* tiers were available, so when an answer comes out thin,
a human can see why.

**Record is honest.** It reports exactly how many notes it stored and how many it skipped as
duplicates. That difference is valuable: on a system that has seen this ticket before, a result of
"stored zero, skipped three" is *proof that the de-duplication works*, and it's the number we'd
watch in production.

---

## 5. The demo that proves it

The scenario we wrote the test for is CD-1002: a customer was charged for eight seats but only
uses five, and the resolution requires a refund — which always needs a human's approval.

Run that ticket all the way through, approve it, then run the **same** ticket through again.

- The first run files the notes.
- The second run files **nothing** — it reports "stored zero, skipped three".

The customer's history doesn't fill up with duplicates, and the refund still requires a human
every single time. Memory makes the system forgetful of trivia and precise about facts.

---

## 6. What Phase 8 changed, in business terms

| Before Phase 8 | After Phase 8 |
|---|---|
| Every ticket is a stranger's first ticket | The third call about the same problem is a thirty-second conversation |
| The customer repeats themselves every time | The system already knows the history |
| Repeated tickets duplicate their notes forever | Duplicates are recognised and skipped |
| A secret pasted in a ticket could be stored forever | Secrets are scrubbed before anything is filed |
| One customer's notes could leak into another's answer | Notes are locked to one customer, tested from both directions |
| An expensive knowledge lookup could run five times for one problem | The first lookup is cached for five minutes |
| A memory outage would stop the platform | A memory outage makes the answer thinner, never broken |

---

## 7. The three sentences to remember

1. **Two tiers, on purpose.** Fast and forgetful for *this ticket*; permanent and careful for
   *this customer*. Different lifespans, different risks, different rules.
2. **Nothing sensitive is ever filed, and nothing crosses a customer.** Scrub before you store,
   scope every read to one customer.
3. **Memory is an enhancement, never a dependency.** Recall never fails a ticket; a write
   failure is reported, not hidden.