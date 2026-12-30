# Design decisions

Each entry gives the choice, the reason and what it costs. Entries marked *planned* are not built yet.

## Project

### Cash mergers, paper traded
Deals have a known price, a public paper trail and a clear outcome, so forecasts can be scored. Cash deals need no short position in the acquirer, which keeps execution simple.
**Cost:** few deals fail, so results on failures will rest on small numbers.

### Judge forecasts on calibration, not profit
A few months of paper profit says little about skill. Forecasts will be compared with the odds implied by the market price and with a simple baseline model. *Planned.*
**Cost:** a less eye-catching headline than a return figure.

### Count paper results after all costs
Commissions, slippage, model and API use, data and hosting come off the paper account from its first trade. Returns are compared with holding Treasury bills over the same period, since each trade ties up money until the deal closes. Merger spreads are small enough for these costs to erase. Real money is considered only much later, if results hold up after all of them. *Planned.* Runs already record their model and token counts, so API costs can be worked out afterwards.
**Cost:** API and hosting costs barely change with trade size, so they look large on a small account. They are reported separately from trading costs.

### Two agents in the live system
A forecaster estimates the odds, and a checker verifies the facts behind them. More agents are added only if evaluation shows they help. Both run today with fake models; real ones are *planned*.

### Test an agent that drafts deal cards
A drafting agent would cut the wait between receiving a filing and being able to run the deal. It will draft the first ten hand-made cards, which are finished before anyone sees its drafts, with an exact quote for each term. Results are compared field by field, with wrong and missing values counted separately. In live use a person approves its cards until the results show which fields can be trusted. *Planned,* after the ten cards are made.
The main experiment keeps using hand-checked cards, so a card error can't be mistaken for the effect of a corrupted fact. A follow-up could corrupt a document and trace the error through the card, the forecast and the check.
**Cost:** ten deals can expose obvious weaknesses but can't prove the agent is reliable.

### Keep the way open for paper trading with no person involved
A paper account may later run on agent-drafted cards that nobody approves. Each card would then record whether a person or an agent approved it, and each run would state which it accepts. Those results are kept apart from results that used hand-checked cards. Orders and risk limits stay in plain code. *Planned.*
**Cost:** a wrong card can lead to a wrong paper trade with nobody to catch it.

### Models never touch orders
Plain code turns a forecast into a position and applies the limits, so the risk rules can be tested and cannot be talked around. *Planned.*

## Data

### Visibility uses received time, not filed time
A replay must show only what this system could have known. A document filed at 4:05pm but downloaded at 6:00pm was not available at 5:00pm.
**Cost:** history can't be backfilled as if it had been collected live.

### Documents are identified by a hash of their content
A corrupted copy of a filing keeps its accession number but gets a new hash, so every record shows which version an agent read. One accession number can also cover several files, and price data has none.
**Cost:** IDs are unreadable, so records also carry the form type and source URL.

### Timezones are required everywhere
A naive timestamp can shift a filing by hours and leak the future into a replay without raising an error. Ruff's DTZ rules check the code, and Pydantic's `AwareDatetime` checks the data.

### A run cannot be dated after it started
`as_of` is the moment a run pretends it is, so it can be in the past or the present but never the future.
**Cost:** a live run must set `as_of` before it records `started_at`.

### Calendar dates are compared in US Eastern
Deal dates such as the announcement have no time, but `as_of` does. 8pm in New York is already the next day in UTC, so the same moment could pass or fail a check depending on how it was written. `as_of` is converted to New York time before its date is used.
**Cost:** a deal that follows another country's calendar would need its own timezone.

### Money is `Decimal`
Merger spreads can be a few cents on a $45 price, and floats can't store most decimal fractions exactly.

### Float amounts are rejected, not converted
Pydantic turns a float into a `Decimal` without complaint, which hides any rounding that already happened. Prices, fees and exchange ratios must arrive as strings, integers or `Decimal`.
**Cost:** deal cards in JSON must quote decimal amounts, as in `"45.10"`.

## Schemas

### Agent outputs are separate from run records
A model returns only its odds, claims and rationale. The harness records the as-of time, model name, prompt version, documents seen and token counts. A model therefore can't set its own date, and a claim citing a document it wasn't shown is rejected.

### Every run states its experiment label
`condition` has no default. If it fell back to `clean`, a corrupted run with a forgotten label would join the clean baseline unnoticed.

### Every claim carries an exact quote
Claims are the link between the pieces: the checker verifies them and the experiment corrupts the facts behind them. The store checks that each quote really appears in the cited document.

### Two outcomes: close, terminate
Every deal ends one way or the other, so the outcomes never overlap, and they match the close-or-break odds implied by the market price. A deal that closes on changed terms counts as closed.
This replaced three outcomes (close, terminate, revise). A revised deal still goes on to close or terminate, so its odds were ambiguous. Raised and cut bids also shared one bucket despite opposite payoffs.
**Cost:** the odds don't show a likely price change. It appears only in the claims and rationale.

### A deal lost to a rival bidder counts as terminated
The forecast is about one agreement with one buyer. If a rival outbids that buyer, the agreement ends, and the rival's offer is a new deal with its own ID. The reason for the ending is to be recorded with the outcome label. *Planned.*
**Cost:** shareholders gain in this case, so a `terminate` label does not always mean a loss.

### Odds that don't sum to 1 are rejected, not rescaled
Rescaling would hide how often a model gets it wrong.
**Cost:** an occasional retry.

### Checker verdicts need evidence
Every verdict except `not_found` must cite a document and a quote. A checking budget of zero is allowed because the experiment needs a no-checking setting.

### Unknown fields are errors
Pydantic ignores unknown fields by default. A misspelled `target_termination_fee` would vanish, and the deal card would wrongly say there is no fee.

### Text is stripped before it is checked
Spaces at the start and end of any text field are removed first, so a blank quote fails the length check and " c1 " still matches claim `c1`. Spacing inside the text is left alone.

### Labels forgive formatting but not meaning
"Financing" and "shareholder vote" are accepted as `financing` and `shareholder_vote`. "Funding" is rejected, because guessing what a model meant would hide mistakes. Each cleanup is logged.
This replaced an earlier rule that required an exact match, which would have spent retries on capital letters.

## Snapshot store

### One SQLite file
SQLite is a database in a single file, built into Python, with no server to run. It gives safe writes, and it can enforce rules itself.
**Cost:** one writer at a time, which is enough for this project.

### The database refuses updates and deletes
Triggers block both on every table, so a record can't be changed even by a bug elsewhere in the code. A corrected deal card is a new card with a later `as_of`, and a replay gets the latest card dated at or before its own `as_of`.

### Checks between records run when a record is saved
A record can only check what it contains. The store holds the documents, cards and runs, so it is where a card's sources are checked against its date, a claim's quote against the document, and a check against its forecast. Nothing can be saved without passing.

### A hidden document looks like a missing one
Asking for a document that hasn't been received yet gives the same error as one that doesn't exist. A different message would reveal that something is coming.

### Quotes must match word for word
Only spacing and line breaks are ignored. A quote must also start and end on whole words and numbers, or "committed" would match inside "uncommitted" and "$45" inside "$45.10".
**Cost:** a quote with a changed capital letter or curly quotation mark is rejected.

### Saving the same text twice keeps the first record
The first time a document was received is when it became known.

### Prices are stored as documents
A price file gets a content hash and a `received_at` like any filing, so one visibility rule covers everything. Tools return the latest file received.

## Running a deal

### The harness fixes the deal and the date
Tools are created for one deal at one moment and have no argument for either, so a model that tries to ask about another date gets an error.

### The model asks, the harness acts
On each turn a model either requests one tool or answers. The harness runs the tool, logs what was opened and stops the agent after a set number of turns. The interface isn't tied to a provider, so a real model needs only a small wrapper.

### `documents_seen` means opened, not listed
A claim may cite only a document whose contents the agent received. The experiment also needs this to tell "never read it" from "read it and missed it".

### Only hand-checked deal cards can be used
A run stops before calling a model if the card isn't marked `human_verified`, since every forecast depends on it.

### A bad answer stops the run
Invalid JSON, invented quotes and unseen documents raise an error, and nothing is saved. Retrying, and keeping a record of failed answers, are *planned* for when a real model is used.

### Claims are checked in the order listed
With a budget of three, the first three claims are checked. This is a placeholder. The experiment will compare it with a random pick, a simple rule such as antitrust and financing first, and an agent that chooses from the list of claims without opening any documents. Every method gets the same token budget, and the choosing agent's own tokens count toward it. *Planned.*
Reading documents may cost more than judging claims, so tokens spent on each are worth measuring too.

### A budget of zero still saves a record
No model is called, and the model name is recorded as `not-called`. The empty record shows that skipping the check was a choice, not a crash.

### Fake models use the same path as real ones
They follow a script but go through the same tools, checks and records, so the tests cover the code a real model will use.
**Cost:** they say nothing about how good a real model's forecasts will be.

## Tooling

### uv with a committed lockfile
Local runs, CI and fresh clones all install the same versions. CI uses `--locked`, so it fails on a stale lockfile instead of testing versions nobody committed.

### Strict type checks, lint and tests on every push
Mistakes are caught before they reach the trading code.
