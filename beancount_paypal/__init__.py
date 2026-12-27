from beancount.core.number import D
from beangulp import Importer
from beancount.core import amount
from beancount.core import flags
from beancount.core import data

from datetime import timedelta
from contextlib import contextmanager

import csv

from . import lang


@contextmanager
def csv_open(filename):
    with open(filename, newline="", encoding="utf-8-sig") as f:
        yield csv.DictReader(f, quotechar='"')


class PaypalImporter(Importer):
    def __init__(
        self,
        email_address,
        account_name,
        checking_account,
        commission_account,
        language=None,
        metadata_map=None,
    ):
        if language is None:
            language = lang.en()

        if metadata_map is None:
            metadata_map = language.metadata_map

        self.email_address = email_address
        self.account_name = account_name
        self.checking_account = checking_account
        self.commission_account = commission_account
        self.language = language
        self.metadata_map = metadata_map

    def account(self, filepath):
        return self.account_name

    def identify(self, filepath):
        if not str(filepath).lower().endswith(".csv"):
            return False

        try:
            with csv_open(filepath) as rows:
                if not rows.fieldnames or not self.language.identify(rows.fieldnames):
                    return False

                email = self.email_address.lower()
                for row in rows:
                    normalized = self.language.normalize_keys(row)
                    sender = (normalized.get("from") or "").lower()
                    recipient = (normalized.get("to") or "").lower()
                    if email in (sender, recipient):
                        return True
        except (OSError, UnicodeDecodeError, csv.Error):
            return False

        return False

    def extract(self, filepath, existing=None):
        entries = []
        last_txn_id = None
        last_net = None
        last_currency = None
        last_was_currency = False
        last_balance = None

        with csv_open(filepath) as rows:
            for index, row in enumerate(rows):
                metadata = {k: row[v] for k, v in self.metadata_map.items()}
                row = self.language.normalize_keys(row)

                if self.language.txn_ignore(row):
                    continue

                row["date"] = self.language.parse_date(row["date"]).date()
                row["gross"] = self.language.decimal(row["gross"])
                row["fee"] = self.language.decimal(row["fee"])
                row["net"] = self.language.decimal(row["net"])

                if row["reference_txn_id"] != last_txn_id:
                    meta = data.new_metadata(filepath, index, metadata)

                    txn = data.Transaction(
                        meta=meta,
                        date=row["date"],
                        flag=flags.FLAG_OKAY,
                        payee=row["name"],
                        narration=row.get("item_title")
                        or row.get("subject")
                        or row.get("note"),
                        tags=set(),
                        links=set(),
                        postings=[],
                    )

                if self.language.txn_from_checking(row["txn_type"]):
                    txn.postings.append(
                        data.Posting(
                            self.checking_account,
                            amount.Amount(-1 * D(row["gross"]), row["currency"]),
                            None,
                            None,
                            None,
                            None,
                        )
                    )

                    txn.postings.append(
                        data.Posting(
                            self.account_name,
                            amount.Amount(D(row["net"]), row["currency"]),
                            None,
                            None,
                            None,
                            None,
                        )
                    )

                elif self.language.txn_currency_conversion(row["txn_type"]):
                    if last_was_currency:
                        txn.postings.append(
                            data.Posting(
                                self.account_name,
                                amount.Amount(D(last_net), last_currency),
                                None,
                                None,
                                None,
                                None,
                            )
                        )
                        txn.postings.append(
                            data.Posting(
                                self.account_name,
                                amount.Amount(D(row["net"]), row["currency"]),
                                None,
                                amount.Amount(
                                    -1 * (D(last_net) / D(row["net"])), last_currency
                                ),
                                None,
                                None,
                            )
                        )
                        last_net = None
                        last_currency = None
                        last_was_currency = False
                    else:
                        last_net = row["net"]
                        last_currency = row["currency"]
                        last_was_currency = True

                else:
                    txn.postings.append(
                        data.Posting(
                            self.account_name,
                            amount.Amount(D(row["net"]), row["currency"]),
                            None,
                            None,
                            None,
                            None,
                        )
                    )

                fee = D(row["fee"].strip() or "0")
                if fee != 0:
                    txn.postings.append(
                        data.Posting(
                            self.commission_account,
                            amount.Amount(-1 * fee, row["currency"]),
                            None,
                            None,
                            None,
                            None,
                        )
                    )

                if row["reference_txn_id"] != last_txn_id:
                    entries.append(txn)
                    last_txn_id = row["txn_id"]

                last_currency = row["currency"]

                raw_balance = (row.get("balance") or "").strip()
                if raw_balance:
                    last_balance = (
                        index,
                        row["date"],
                        D(self.language.decimal(raw_balance)),
                        row["currency"],
                    )

        if last_balance is not None:
            bal_index, bal_date, bal_amount, bal_currency = last_balance
            meta = data.new_metadata(filepath, bal_index + 1)
            entries.append(
                data.Balance(
                    meta,
                    bal_date + timedelta(days=1),
                    self.account_name,
                    amount.Amount(bal_amount, bal_currency),
                    None,
                    None,
                )
            )

        return entries

    def date(self, filepath):
        """Return the date associated with this file."""
        try:
            entries = self.extract(filepath)
            if entries:
                return max(entry.date for entry in entries if hasattr(entry, "date"))
        except Exception:
            pass
        return None

    def filename(self, filepath):
        """Return the archival filename for the given file."""
        # PayPal files don't have a standard naming pattern, so return None
        return None
