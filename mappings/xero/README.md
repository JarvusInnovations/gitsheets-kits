# Xero sync module

Keeps a raw mirror of one Xero organisation on a gitsheets branch, read straight from Xero's
API, and [the general ledger](#the-general-ledger) from a report a person exports. It only reads from Xero, and it only mirrors: it maps nothing into the kits' own records.
What must be true of it is in [specs/sync-modules.md](../../specs/sync-modules.md), *The Xero
module*, *Raw mirrors* and *Reading an API*.

It needs Python 3.11+, `git` and `gitsheets-axi` 2.22 or later (set `SHEETS_AXI` to override).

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

It asks for read-only scopes. Journals need a scope Xero gives only to apps on some plans:
`--scope accounting.journals.read` adds it, and the consent fails if the app cannot have it.
Without it, take [the general ledger](#the-general-ledger) from a report. Receipts and expense
claims need an older scope new apps do not get.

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
lines, and those are not mirrored. Neither are other reports, history, or the content of attached
files. `HasAttachments` says a record has some, and the `files` sheet lists the file library.

## Laying out the mirror

Transactions are filed by the year and month of their own date, then Xero's id, such as
`invoices/2026/03/<InvoiceID>.toml`. Lists are filed by the id alone, such as
`contacts/<ContactID>.toml`.

| Sheets | Filed by |
| --- | --- |
| `invoices` (bills too), `credit-notes`, `quotes`, `purchase-orders`, `payments`, `batch-payments`, `prepayments`, `overpayments`, `bank-transactions`, `bank-transfers`, `manual-journals`, `receipts` | `Date` |
| `journals` | `JournalDate` |
| `general-ledger-journals`, from a person's export | `Date` |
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
  [layout.toml](layout.toml), without `general-ledger-journals`: that sheet is not the API's, keeps
  the layout the module ships, and is refused here.
- The mirror remembers it, so later runs need no `--layout`. For the same reason a mirror that
  exists keeps its old layout, also when the module's own changes, until one run with `--layout`.

## The general ledger

The API gives an ordinary app the documents (invoices, payments, bank transactions) but not the
ledger they post to. Xero's screens give it as a report, which a person exports and
`import-ledger` reads into the mirror.

**Why not the API.** At the time of writing (January 2027) an app made since March 2, 2026 gets
Xero's granular scopes, and the Journals endpoint is offered only on the Advanced and Enterprise
plans, or the Builder plan for an app of a single organisation, each with a security assessment and
Xero's approval. Check Xero's [plans](https://developer.xero.com/pricing),
[single-organisation plans](https://developer.xero.com/single-org-app-pricing) and
[scopes FAQ](https://developer.xero.com/faq/granular-scopes) before you rely on this. If your app
can read `journals`, you do not need the report.

### Export it from Xero

You need a Xero user who may see reports. Labels may differ a little in your Xero.

1. Open the list of all reports (under *Accounting* or *Reporting*, then *Reports*) and choose
   **General Ledger Detail**. Not *General Ledger Summary* or *Account Transactions*.
2. **Accounts:** select all of them. Leave **Filter** empty. A journal with a line missing does
   not balance, and the import refuses it.
3. **Date range:** from the first day of the books, or earlier, to the last day you want. A
   later first day works too, but then the import compares only that part with the mirror.
4. **Columns:** tick these. Their order does not matter.

   | Tick | Columns |
   | --- | --- |
   | Always: the import refuses a file without them | **Journal ID**, Date, Source, Debit, Credit |
   | Also, for a ledger you can work with | Account Code, Account Type, Description, Invoice Number, Reference, Related account |
   | If you use them | Each of your tracking categories, listed under its own name; Gross, Net, Tax, Tax Rate, Tax Rate Name |

   **Journal ID may not be ticked at first, and nothing can stand in for it.** It is what joins
   the lines of one journal. Tick the same columns every time, because a column more or less
   changes every journal that uses it.
5. **Grouping/Summarizing:** *Group by*, **Account Code & Name**. Not *Summarize by*, which leaves
   out the lines, and not *None*, which leaves out the totals the import checks against.
6. **Accounts to include:** *With transactions or non-zero balance*.
7. If Xero offers an accounting basis (look under *More*), choose **accrual**.
8. Press **Update**, wait for the report to show, then export it to **Excel**, not PDF or Google
   Sheets. Do not open and save the file again before the import: a spreadsheet program may
   rewrite its numbers.

**Is it complete?** Look at the file before you close Xero:

- The heading has your organisation's name and the whole period you asked for.
- The last row is *Total*.
- The first and last days you know of have their postings.
- The closing balance of a bank account, and of one or two others, is what Xero's Trial Balance
  shows for the last day.

The import checks that every journal balances and that each account's lines add up to the report's
own *Net movement*. It cannot see a journal that lies wholly in accounts you left out, or that is
dated outside the period.

**Keep the file.** The mirror does not hold it, only its name, size and SHA-256, so you can later
prove which file the sheet came from. Where to keep it is up to you. It holds the whole ledger, so
treat it as you treat the books.

### Import it

```bash
mappings/xero/xero_sync.py import-ledger <repo> --branch mirror/xero --file <the exported file>
```

It needs no credentials and asks Xero nothing. `--dry-run` reads, checks and reports only. If it
cannot read the period in the report's heading, give it: `--from 2020-01-01 --to 2026-12-31`.

**Run it again with a newer, longer export** whenever you want the ledger brought up to date. What
happens to each journal:

| The journal is | What happens |
| --- | --- |
| In the export, not in the mirror | It is added |
| In both, the same | Nothing. If that is so of all of them and the file was read before, there is no commit |
| In both, but different | It is named with the fields that differ, **nothing is written**, and the exit code is 1 |
| In the mirror and dated in the export's period, but not in the export | The same |
| In the mirror, dated outside the export's period | It stays |

`--replace` then takes the export as it is, for the whole of its period: changed journals are
rewritten and missing ones removed, in one commit. Look at the list first. The usual reasons:

- **A document was edited or voided in Xero.** Its journal leaves the report, and an edited one
  can come back under a new number. This is what `--replace` is for. The new journal is not added
  without it, since the old and the new one together would count the posting twice.
- **The columns differ** from last time. Export again with the same ones; `general-ledger-exports`
  lists them.
- **The export is an older one** than the mirror has. Do not replace.

### What it holds

**`general-ledger-journals`** has one record per journal, at `<year>/<month>/<JournalID>.toml`:

```toml
Date = "2026-01-05"
JournalID = "7"
Source = "Receive Money"
date_month = "01"
date_year = "2026"

[[JournalLines]]
Account = "090 - Till"
AccountCode = "090"
Credit = "0"
Debit = "30.3000"
Description = "Two kites"

[[JournalLines]]
Account = "200 - Sales"
AccountCode = "200"
Credit = "30.3000"
Debit = "0"

[JournalLines.OtherColumns]
Shop = "North"
```

| Field | What it is |
| --- | --- |
| `JournalID` | The report's own number. **It is not the id of an invoice, payment or any other record in the mirror,** and the report gives none. The numbers have gaps, which are no sign of a missing line. |
| `Date` | The day, as ISO 8601. In the file it is an Excel day number. A time of day is kept where the file has one. |
| `Source` | The kind of thing that posted it, such as `Payable Invoice` or `Spend Money`. **It is absent where the report's cell is empty,** as seen on depreciation and disposals of fixed assets. Those are postings like any other: do not filter them out. |
| `JournalLines` | The lines, in the report's order, which goes by account. |
| `Account` | The heading the line stood under. |
| `AccountCode`, `AccountType`, `Description`, `InvoiceNumber`, `Reference`, `RelatedAccount`, `Gross`, `Net`, `Tax`, `TaxRate`, `TaxRateName` | The columns of those names, and `AccountName` for the column *Account*. Bank accounts may have no code. |
| `Debit`, `Credit` | The amount as the decimal text in the file, such as `30.3000`, and `0` on the other side. Read them as decimals, never as floats. |
| `OtherColumns` | Every other column, under the name in its header. These are your tracking categories. |
| `date_year`, `date_month` | Added for the path. |

An empty cell is a field left out. *Running Balance* is not kept: it can be 0 on every line, and
where it is not it depends on the first day of the report. The opening, closing and total rows are
not kept either, because they follow from the lines.

**`general-ledger-exports`** has one record per file, named by its SHA-256: its name and size, the
report's title, organisation, period and columns, and how many journals and lines it had. It says
in `obtained` that a person exported it, so nobody takes it for API data. In `sync-collections`,
`read_through` of these two sheets is the time of the import, not of the export.

### How to use it beside the documents

It is a ledger of postings. **It adds to the API's documents and replaces none of them.** The
documents have ids, contacts, due dates, line items and links; the ledger has what reached each
account. For balances, use the ledger alone. Never add a document's amount to its
journal's: they are the same event.

Some postings have no document an ordinary new app can read, so the ledger is the only record of
them. Kinds seen so far:

| Postings | `Source` | In the API |
| --- | --- | --- |
| Depreciation and disposals from the fixed asset register | empty | The assets themselves, not their postings |
| Expense claims and their payments | `Expense Claim`, `Expense Claim Payment` | Expense claims and receipts are [deprecated](https://developer.xero.com/documentation/api/accounting/expenseclaims) and under an older scope new apps do not get |
| Small differences booked in a bank reconciliation | `Adjustment` | None |
| Opening balances from a conversion to Xero | `Conversion Balance Journal` | None |

Look at the `Source` values in your own ledger: there may be others.

## Files

| File | What it is |
| --- | --- |
| `module.toml` | The manifest: the sheets, their Xero resources and ids |
| `layout.toml` | Where a new mirror files its records |
| `sheets/` | The sheet a new mirror starts with |
| `xero_sync.py` | The commands, and how each collection is read |
| `ledger_export.py` | Reads and checks the exported General Ledger Detail |
| `tests/` | The tests, against an invented Xero and an invented export on the same machine |

What is not Xero's own is in `sync/mirror.py` and `sync/api.py`, for the next module to use.
