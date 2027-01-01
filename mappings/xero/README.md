# Xero sync module

Keeps a raw mirror of one Xero organisation on a gitsheets branch, read straight from Xero's
API. It only reads from Xero, and it only mirrors: it maps nothing into the kits' own records.
What must be true of it is in [specs/sync-modules.md](../../specs/sync-modules.md), *The Xero
module*, *Raw mirrors* and *Reading an API*.

It needs Python 3.11+, `git` and `gitsheets-axi` 2.21 or later (set `SHEETS_AXI` to override).

## Authorise it once

1. In the [Xero developer portal](https://developer.xero.com/app/manage), make an app of the type
   *Mobile or desktop app* (PKCE, no secret), with the redirect address
   `http://localhost:5297/callback`.
2. Run this. It prints an address for a person to open, and saves what comes back. The browser
   ends on a page that does not load; paste that page's whole address into the terminal.

   ```bash
   mappings/xero/xero_sync.py authorise --env-file ~/.config/xero-mirror.env --client-id <the app's client id>
   ```

3. If the authorisation reaches several organisations, add `XERO_TENANT_ID=<the one to mirror>`
   to that file.

It asks for read-only scopes. Journals need a scope Xero gives only to some plans:
`--scope accounting.journals.read` adds it, and the consent fails if the app cannot have it.
Receipts and expense claims need an older scope new apps do not get.

**The credentials file** holds `XERO_CLIENT_ID`, `XERO_REFRESH_TOKEN`, optionally `XERO_TENANT_ID`,
and `XERO_CLIENT_SECRET` for an app that has one. Keep it outside any repository. Xero replaces
the refresh token on every use, so the module writes the new one into the file before it does
anything else. For the same reason, never use a copy of the file on a second machine: the first
to run makes the other's token useless. The other values may come from the environment.

## Run it

```bash
python3 -I sync/run.py init-mirror xero <repo>                          # once: starts the branch mirror/xero
python3 -I sync/run.py mirror xero <repo> -- --env-file <file>          # every time
python3 -I sync/run.py validate xero <repo> --ref mirror/xero
```

Each run is one commit, or none when nothing changed. The first reads everything, later ones
mostly what changed. Options after `--`:

| Option | What it does |
| --- | --- |
| `--full` | Reads every record again. Worth doing now and then: Xero changes some fields, such as a contact's balance, without marking the record as changed. |
| `--since <time>` | Asks for changes since an earlier time than the mirror's own. |
| `--remove` | Takes out records that a list read whole no longer returns. Each is first asked for by its id, one call each, and stays unless Xero answers 404. With `--full` it covers every sheet. Without it they are counted and stay. |
| `--layout <file>` | Files the sheets anew (below). |
| `--dry-run` | Reads and reports, writes nothing. |

**When Xero refuses a collection**, the run goes on, prints `REFUSED` and records it in the
`sync-collections` sheet, with the HTTP status. The next run asks again. If
the mirror has read that collection before, the run also ends with exit code 5, so a scheduled
job notices, and does so until the access is back.

**When a run stops**, run it again with the same options: the collections it had finished are
not asked for again. Xero allows 60 calls a minute and 1,000 or 5,000 a day per organisation,
depending on the app's plan. The module waits out the minute and stops before the day is spent.
A first run takes one call per 1,000 records for the large collections, and one or a few for
each other.

## What the mirror holds

One sheet per collection, one TOML file per record, with Xero's own field names. The only
changes: a null field is left out, a list TOML cannot hold is kept as its JSON text, and a sheet
may have the fields its layout adds. Dates stay as Xero writes them, such as
`/Date(1767225600000+0000)/`. A field of a record that is absent was null or not sent.

Xero's lists leave some things out that it gives only record by record, such as a budget's
lines, and those are not mirrored. Neither are reports, history, or the content of attached
files. `HasAttachments` says a record has some, and the `files` sheet lists the file library.

## Laying out the mirror

Transactions are filed by the year and month of their own date, then Xero's id, such as
`invoices/2026/03/<InvoiceID>.toml`. Lists are filed by the id alone, such as
`contacts/<ContactID>.toml`.

| Sheets | Filed by |
| --- | --- |
| `invoices` (bills too), `credit-notes`, `quotes`, `purchase-orders`, `payments`, `batch-payments`, `prepayments`, `overpayments`, `bank-transactions`, `bank-transfers`, `manual-journals`, `receipts` | `Date` |
| `journals` | `JournalDate` |
| Every other sheet, `repeating-invoices`, `expense-claims` and `linked-transactions` among them | the id alone |

The year and month are stored on the record as `date_year` and `date_month`, which are not
Xero's own fields.

- **An edited date moves the record.** The next sync takes the old file away and writes the new
  one in the same commit, and counts it under `moved`, apart from `added` and `changed`. The path
  is what other records refer to it by, so a reference to the old path has to follow.
- **A record without a date** is filed under `none/none/`. Xero can send one, for example an
  invoice nobody finished.
- **A date that makes no sense is filed as it says.** You may meet one, such as a payment
  dated in the year 2999. One that is not a date at all stops the sync, which names the sheet and
  the record, because filing it anywhere would be a guess.
- **After every sync** the module checks that no id is at two paths in its sheet. If one is, the
  sync fails and writes nothing.

To file a sheet differently, write a layout file and give it with `--layout`:

```toml
[sheets.bank-transactions]
path = "${{ BankAccount.AccountID }}/${{ date_year }}/${{ date_month }}/${{ BankTransactionID }}"
fields = { date_year = "Date:year", date_month = "Date:month" }
```

- `path` is a gitsheets path template. What it gives is the record's key: a reference to the
  record names it with the partition, as in `2026/03/<InvoiceID>`. It may use any field every record of the sheet has.
- `fields` adds fields to each record: the year or the month, in UTC, of a date field. A record
  without the date gets `none`. An account in the path, as here, splits a very large sheet.
- The file is the whole layout: a sheet it does not name is filed by id alone. Start from
  [layout.toml](layout.toml).
- The mirror remembers it, so later runs need no `--layout`. For the same reason a mirror that
  exists keeps its old layout, also when the module's own changes, until one run with `--layout`.

## Files

| File | What it is |
| --- | --- |
| `module.toml` | The manifest: the sheets, their Xero resources and ids |
| `layout.toml` | Where a new mirror files its records |
| `sheets/` | The sheet a new mirror starts with |
| `xero_sync.py` | The commands, and how each collection is read |
| `tests/` | The tests, against an invented Xero on the same machine |

What is not Xero's own is in `sync/mirror.py` and `sync/api.py`, for the next module to use.
