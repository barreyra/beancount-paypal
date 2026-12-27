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
        default_expense_account=None,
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
        self.default_expense_account = default_expense_account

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
        last_date = None
        conversion_leg = None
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

                is_checking = self.language.txn_from_checking(row["txn_type"])
                is_conversion = self.language.txn_currency_conversion(row["txn_type"])
                ref_id = (row.get("reference_txn_id") or "").strip()

                is_linked = (
                    conversion_leg is not None
                    and is_conversion
                    and row["date"] == last_date
                ) or (
                    bool(ref_id)
                    and ref_id == last_txn_id
                    and row["date"] == last_date
                    and (is_checking or is_conversion)
                )

                if not is_linked:
                    conversion_leg = None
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

                if is_checking:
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

                elif is_conversion:
                    if conversion_leg is not None:
                        prev_net, prev_currency = conversion_leg
                        txn.postings.append(
                            data.Posting(
                                self.account_name,
                                amount.Amount(prev_net, prev_currency),
                                None,
                                None,
                                None,
                                None,
                            )
                        )
                        curr_net = D(row["net"])
                        price = (
                            amount.Amount(-1 * (prev_net / curr_net), prev_currency)
                            if curr_net != 0
                            else None
                        )
                        txn.postings.append(
                            data.Posting(
                                self.account_name,
                                amount.Amount(curr_net, row["currency"]),
                                None,
                                price,
                                None,
                                None,
                            )
                        )
                        conversion_leg = None
                    else:
                        conversion_leg = (D(row["net"]), row["currency"])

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

                if (
                    self.default_expense_account
                    and not is_checking
                    and not is_conversion
                ):
                    gross = D(row["gross"])
                    if gross != 0:
                        txn.postings.append(
                            data.Posting(
                                self.default_expense_account,
                                amount.Amount(-1 * gross, row["currency"]),
                                None,
                                None,
                                None,
                                None,
                            )
                        )

                if not is_linked:
                    entries.append(txn)
                    last_txn_id = (row.get("txn_id") or "").strip() or None
                    last_date = row["date"]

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

    def cmp(self, entry1, entry2):
        """Compare two entries for deduplication using uuid metadata when available."""
        if isinstance(entry1, data.Balance) and isinstance(entry2, data.Balance):
            return (
                entry1.date == entry2.date
                and entry1.account == entry2.account
                and entry1.amount == entry2.amount
            )

        if isinstance(entry1, data.Transaction) and isinstance(
            entry2, data.Transaction
        ):
            id1 = entry1.meta.get("uuid") if entry1.meta else None
            id2 = entry2.meta.get("uuid") if entry2.meta else None
            if id1 and id2:
                return id1 == id2

        return super().cmp(entry1, entry2)
