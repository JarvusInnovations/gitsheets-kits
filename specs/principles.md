# Principles

Rules that shape every contract and sheet in the kits. A spec or contract that disagrees
with one of these is wrong.

## A repository is read all or nothing

Anyone who can read a repository reads everything in it. Narrower access is the job of an
API gateway in front of the repository; direct access to the repository is only for people
with full access.

So data is never split into its own sheet, file or repository to control who sees it, or to
give it its own review rules or code owners. Embed what belongs together on the record it
describes. A sheet of its own needs a reason in how the data is written: who writes it, how
often, and what a check compares. The done-through sheet is one: the person record is
written rarely, by an administrator, and is shared with other apps, while the done-through
date is moved every week by the person or their agent, and its check compares two commits.

## Imports are faithful; what the kit creates is normalized

An importer carries what the source recorded, as the source recorded it, denormalized
where the source is. It never matches or normalizes records opportunistically: it does not,
for example, try to match the rate stamped on an entry to an invoice line, or rebuild rules
from recorded values. What the source holds that no kit field fits stays in the
importer's own extension fields (`x_<system>`), unchanged.

Records the kit creates itself are normalized: one home per fact. So the rate of an
imported billed entry is its stamp (`billed_rate`), and the rate of an entry the kit bills
is the unit amount of its invoice line.
