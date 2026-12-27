import csv
import datetime
import tempfile
import unittest
from pathlib import Path

from beancount import loader
from beancount.core import amount, data, flags
from beancount.core.number import D
from beancount.parser import printer
from beangulp import extract as bg_extract

from beancount_paypal import PaypalImporter, lang

EN_HEADERS = [
    "Date",
    "Time",
    "TimeZone",
    "Name",
    "Type",
    "Status",
    "Currency",
    "Gross",
    "Fee",
    "Net",
    "From Email Address",
    "To Email Address",
    "Transaction ID",
    "Reference Txn ID",
    "Receipt ID",
    "Item Title",
    "Subject",
    "Note",
    "Balance",
]

DE_HEADERS = [
    "Datum",
    "Uhrzeit",
    "Zeitzone",
    "Name",
    "Typ",
    "Status",
    "Währung",
    "Brutto",
    "Gebühr",
    "Netto",
    "Absender E-Mail-Adresse",
    "Empfänger E-Mail-Adresse",
    "Transaktionscode",
    "Zugehöriger Transaktionscode",
    "Empfangsnummer",
    "Artikelbezeichnung",
    "Betreff",
    "Hinweis",
    "Guthaben",
]

FR_HEADERS = [
    "Date",
    "Heure",
    "Fuseau horaire",
    "Nom",
    "Type",
    "État",
    "Devise",
    "Avant commission",
    "Commission",
    "Net",
    "De l'adresse email",
    "À l'adresse email",
    "Numéro de transaction",
    "Numéro de la transaction de référence",
    "Numéro de facture",
    "Titre de l'objet",
    "Objet",
    "Remarque",
    "Solde",
]


def _write_csv(
    directory, filename, headers, rows, *, encoding="utf-8-sig", defaults=None
):
    path = Path(directory) / filename
    with open(path, "w", newline="", encoding=encoding) as f:
        writer = csv.DictWriter(f, fieldnames=headers, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for row in rows:
            merged = {h: "" for h in headers}
            if defaults:
                merged.update(defaults)
            merged.update(row)
            writer.writerow(merged)
    return str(path)


class TestPaypalImporter(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

    def _make_importer(self, **kwargs):
        params = {
            "email_address": "alice@example.com",
            "account_name": "Assets:PayPal",
            "checking_account": "Assets:Checking",
            "commission_account": "Expenses:Fees:PayPal",
        }
        params.update(kwargs)
        return PaypalImporter(**params)

    def _write_en_csv(self, rows, filename="paypal_en.csv", headers=EN_HEADERS):
        return _write_csv(
            self.tmpdir.name,
            filename,
            headers,
            rows,
            defaults={
                "Time": "12:00:00",
                "TimeZone": "CET",
                "Status": "Completed",
                "Currency": "EUR",
                "Fee": "0,00",
            },
        )

    def test_account_filename_and_default_language(self):
        importer = self._make_importer()
        self.assertEqual(importer.account("any.csv"), "Assets:PayPal")
        self.assertIsNone(importer.filename("any.csv"))
        self.assertIsInstance(importer.language, lang.en)

    def test_identify_en_csv(self):
        path = self._write_en_csv(
            [
                {
                    "Date": "15/03/2024",
                    "Name": "Coffee Shop",
                    "Type": "Express Checkout Payment",
                    "Gross": "-4,50",
                    "Net": "-4,50",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "TXN001",
                    "Balance": "95,50",
                },
                {
                    "Date": "16/03/2024",
                    "Name": "Book Store",
                    "Type": "Website Payment",
                    "Gross": "-15,00",
                    "Net": "-15,00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "books@example.com",
                    "Transaction ID": "TXN002",
                    "Balance": "80,50",
                },
            ]
        )

        self.assertTrue(self._make_importer().identify(path))
        self.assertFalse(
            self._make_importer(email_address="other@example.com").identify(path)
        )
        self.assertFalse(self._make_importer(language=lang.de()).identify(path))
        self.assertFalse(self._make_importer(language=lang.fr()).identify(path))

    def test_identify_rejects_non_paypal_csv(self):
        path = _write_csv(
            self.tmpdir.name,
            "other.csv",
            ["Date", "Description", "Amount"],
            [
                {"Date": "2024-03-15", "Description": "Coffee", "Amount": "-4.50"},
                {"Date": "2024-03-16", "Description": "Lunch", "Amount": "-12.00"},
            ],
        )
        self.assertFalse(self._make_importer().identify(path))

    def test_identify_rejects_non_csv_and_unreadable_files(self):
        importer = self._make_importer()

        pdf_path = Path(self.tmpdir.name) / "statement.pdf"
        pdf_path.write_bytes(b"%PDF-1.4\n\xff\xfe\x00\x01binary")
        self.assertFalse(importer.identify(str(pdf_path)))

        ofx_path = Path(self.tmpdir.name) / "statement.ofx"
        ofx_path.write_text("OFXHEADER:100\nDATA:OFXSGML\n", encoding="utf-8")
        self.assertFalse(importer.identify(str(ofx_path)))

        bad_utf8_csv = Path(self.tmpdir.name) / "latin1.csv"
        bad_utf8_csv.write_bytes(b"Date,Name\n15/03/2024,\xff\xfe\n")
        self.assertFalse(importer.identify(str(bad_utf8_csv)))

        nul_csv = Path(self.tmpdir.name) / "corrupt.csv"
        nul_csv.write_bytes(b"Date,Name\n15/03/2024,foo\x00bar\n")
        self.assertFalse(importer.identify(str(nul_csv)))

        missing_csv = Path(self.tmpdir.name) / "does_not_exist.csv"
        self.assertFalse(importer.identify(str(missing_csv)))

    def test_identify_empty_and_header_only_csv(self):
        importer = self._make_importer()

        empty_csv = Path(self.tmpdir.name) / "empty.csv"
        empty_csv.write_text("", encoding="utf-8")
        self.assertFalse(importer.identify(str(empty_csv)))

        header_only = self._write_en_csv([], filename="header_only.csv")
        self.assertFalse(importer.identify(header_only))

    def test_identify_single_row_csv(self):
        path = self._write_en_csv(
            [
                {
                    "Date": "15/03/2024",
                    "Name": "Coffee Shop",
                    "Type": "Express Checkout Payment",
                    "Gross": "-4,50",
                    "Net": "-4,50",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "TXN001",
                    "Balance": "95,50",
                },
            ],
            filename="SINGLE.CSV",
        )

        self.assertTrue(self._make_importer().identify(path))
        self.assertFalse(
            self._make_importer(email_address="other@example.com").identify(path)
        )

    def test_identify_email_on_later_row_and_case_insensitive(self):
        path = self._write_en_csv(
            [
                {
                    "Date": "15/03/2024",
                    "Name": "",
                    "Type": "Bank Deposit to PP Account ",
                    "Gross": "50,00",
                    "Net": "50,00",
                    "Transaction ID": "TXN001",
                    "Balance": "50,00",
                },
                {
                    "Date": "16/03/2024",
                    "Name": "Coffee Shop",
                    "Type": "Express Checkout Payment",
                    "Gross": "-4,50",
                    "Net": "-4,50",
                    "From Email Address": "Alice@Example.COM",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "TXN002",
                    "Balance": "45,50",
                },
            ]
        )

        self.assertTrue(self._make_importer().identify(path))

    def test_extract_en_payments_narration_and_balance(self):
        path = self._write_en_csv(
            [
                {
                    "Date": "15/03/2024",
                    "Name": "Electronics Store",
                    "Type": "Express Checkout Payment",
                    "Gross": "-1.234,56",
                    "Net": "-1.234,56",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "store@example.com",
                    "Transaction ID": "TXN001",
                    "Item Title": "Monitor",
                    "Balance": "500,00",
                },
                {
                    "Date": "18/03/2024",
                    "Name": "Bob",
                    "Type": "General Payment",
                    "Gross": "50,00",
                    "Net": "50,00",
                    "From Email Address": "bob@example.com",
                    "To Email Address": "alice@example.com",
                    "Transaction ID": "TXN002",
                    "Note": "Dinner split",
                    "Balance": "550,00",
                },
            ]
        )

        importer = self._make_importer()
        entries = importer.extract(path)

        self.assertEqual(len(entries), 3)

        txn1, txn2, bal = entries
        self.assertIsInstance(txn1, data.Transaction)
        self.assertEqual(txn1.date, datetime.date(2024, 3, 15))
        self.assertEqual(txn1.payee, "Electronics Store")
        self.assertEqual(txn1.narration, "Monitor")
        self.assertEqual(txn1.meta["uuid"], "TXN001")
        self.assertEqual(txn1.meta["sender"], "alice@example.com")
        self.assertEqual(txn1.meta["recipient"], "store@example.com")
        self.assertEqual(len(txn1.postings), 1)
        self.assertEqual(txn1.postings[0].account, "Assets:PayPal")
        self.assertEqual(txn1.postings[0].units.number, D("-1234.56"))
        self.assertEqual(txn1.postings[0].units.currency, "EUR")

        self.assertIsInstance(txn2, data.Transaction)
        self.assertEqual(txn2.date, datetime.date(2024, 3, 18))
        self.assertEqual(txn2.payee, "Bob")
        self.assertEqual(txn2.narration, "Dinner split")
        self.assertEqual(txn2.postings[0].units.number, D("50.00"))

        self.assertIsInstance(bal, data.Balance)
        self.assertEqual(bal.date, datetime.date(2024, 3, 19))
        self.assertEqual(bal.account, "Assets:PayPal")
        self.assertEqual(bal.amount.number, D("550.00"))
        self.assertEqual(bal.amount.currency, "EUR")

        self.assertEqual(importer.date(path), datetime.date(2024, 3, 19))

    def test_extract_without_optional_columns(self):
        required_headers = EN_HEADERS[:-4]
        path = self._write_en_csv(
            [
                {
                    "Date": "20/03/2024",
                    "Name": "Coffee Shop",
                    "Type": "Express Checkout Payment",
                    "Gross": "-4,50",
                    "Net": "-4,50",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "TXN001",
                },
                {
                    "Date": "21/03/2024",
                    "Name": "Tea Shop",
                    "Type": "Express Checkout Payment",
                    "Gross": "-3,00",
                    "Net": "-3,00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "tea@example.com",
                    "Transaction ID": "TXN002",
                },
            ],
            headers=required_headers,
        )

        importer = self._make_importer()
        self.assertTrue(importer.identify(path))
        entries = importer.extract(path)

        self.assertEqual(len(entries), 2)
        self.assertTrue(all(isinstance(e, data.Transaction) for e in entries))
        self.assertIsNone(entries[0].narration)
        self.assertEqual(importer.date(path), datetime.date(2024, 3, 21))

    def test_extract_linked_currency_conversion_and_bank_deposit(self):
        path = self._write_en_csv(
            [
                {
                    "Date": "22/03/2024",
                    "Name": "US Merchant",
                    "Type": "Express Checkout Payment",
                    "Currency": "USD",
                    "Gross": "-10,00",
                    "Net": "-10,00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "merchant@example.com",
                    "Transaction ID": "TXN100",
                    "Item Title": "Widget",
                    "Balance": "-10,00",
                },
                {
                    "Date": "22/03/2024",
                    "Name": "",
                    "Type": "General Currency Conversion",
                    "Currency": "EUR",
                    "Gross": "-9,00",
                    "Net": "-9,00",
                    "Transaction ID": "TXN101",
                    "Reference Txn ID": "TXN100",
                    "Balance": "-9,00",
                },
                {
                    "Date": "22/03/2024",
                    "Name": "",
                    "Type": "General Currency Conversion",
                    "Currency": "USD",
                    "Gross": "10,00",
                    "Net": "10,00",
                    "Transaction ID": "TXN102",
                    "Reference Txn ID": "TXN100",
                    "Balance": "0,00",
                },
                {
                    "Date": "22/03/2024",
                    "Name": "",
                    "Type": "Bank Deposit to PP Account ",
                    "Currency": "EUR",
                    "Gross": "9,00",
                    "Net": "9,00",
                    "Transaction ID": "TXN103",
                    "Reference Txn ID": "TXN100",
                    "Balance": "0,00",
                },
            ]
        )

        entries = self._make_importer().extract(path)
        self.assertEqual(len(entries), 2)

        txn, bal = entries
        self.assertIsInstance(txn, data.Transaction)
        self.assertEqual(len(txn.postings), 5)

        self.assertEqual(txn.postings[0].account, "Assets:PayPal")
        self.assertEqual(txn.postings[0].units.number, D("-10.00"))
        self.assertEqual(txn.postings[0].units.currency, "USD")

        self.assertEqual(txn.postings[1].account, "Assets:PayPal")
        self.assertEqual(txn.postings[1].units.number, D("-9.00"))
        self.assertEqual(txn.postings[1].units.currency, "EUR")

        self.assertEqual(txn.postings[2].account, "Assets:PayPal")
        self.assertEqual(txn.postings[2].units.number, D("10.00"))
        self.assertEqual(txn.postings[2].units.currency, "USD")
        self.assertEqual(txn.postings[2].price.number, D("0.9"))
        self.assertEqual(txn.postings[2].price.currency, "EUR")

        self.assertEqual(txn.postings[3].account, "Assets:Checking")
        self.assertEqual(txn.postings[3].units.number, D("-9.00"))
        self.assertEqual(txn.postings[3].units.currency, "EUR")

        self.assertEqual(txn.postings[4].account, "Assets:PayPal")
        self.assertEqual(txn.postings[4].units.number, D("9.00"))
        self.assertEqual(txn.postings[4].units.currency, "EUR")

        self.assertIsInstance(bal, data.Balance)
        self.assertEqual(bal.amount.number, D("0.00"))
        self.assertEqual(bal.amount.currency, "EUR")

    def test_extract_custom_metadata_map(self):
        path = self._write_en_csv(
            [
                {
                    "Date": "25/03/2024",
                    "Name": "Shop",
                    "Type": "Website Payment",
                    "Gross": "-12,00",
                    "Net": "-12,00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "TXN200",
                    "Receipt ID": "RCPT99",
                    "Balance": "0,00",
                },
                {
                    "Date": "26/03/2024",
                    "Name": "Shop",
                    "Type": "Website Payment",
                    "Gross": "-5,00",
                    "Net": "-5,00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "TXN201",
                    "Receipt ID": "RCPT100",
                    "Balance": "-5,00",
                },
            ]
        )

        importer = self._make_importer(
            metadata_map={"uuid": "Transaction ID", "receipt": "Receipt ID"}
        )
        entries = importer.extract(path)
        self.assertEqual(entries[0].meta["uuid"], "TXN200")
        self.assertEqual(entries[0].meta["receipt"], "RCPT99")
        self.assertNotIn("sender", entries[0].meta)

    def test_identify_and_extract_de(self):
        path = _write_csv(
            self.tmpdir.name,
            "paypal_de.csv",
            DE_HEADERS,
            [
                {
                    "Datum": "15.03.2024",
                    "Uhrzeit": "10:00:00",
                    "Zeitzone": "MEZ",
                    "Name": "Bäckerei",
                    "Typ": "Express-Kaufzahlung",
                    "Status": "Abgeschlossen",
                    "Währung": "EUR",
                    "Brutto": "-12,50",
                    "Gebühr": "0,00",
                    "Netto": "-12,50",
                    "Absender E-Mail-Adresse": "alice@example.com",
                    "Empfänger E-Mail-Adresse": "shop@example.de",
                    "Transaktionscode": "DE001",
                    "Artikelbezeichnung": "Brot",
                    "Guthaben": "-12,50",
                },
                {
                    "Datum": "15.03.2024",
                    "Uhrzeit": "10:00:01",
                    "Zeitzone": "MEZ",
                    "Name": "",
                    "Typ": "Bankgutschrift auf PayPal-Konto",
                    "Status": "Abgeschlossen",
                    "Währung": "EUR",
                    "Brutto": "12,50",
                    "Gebühr": "0,00",
                    "Netto": "12,50",
                    "Transaktionscode": "DE002",
                    "Zugehöriger Transaktionscode": "DE001",
                    "Guthaben": "0,00",
                },
            ],
        )

        importer = self._make_importer(language=lang.de())
        self.assertTrue(importer.identify(path))
        self.assertFalse(self._make_importer(language=lang.en()).identify(path))

        entries = importer.extract(path)
        self.assertEqual(len(entries), 2)
        txn, bal = entries
        self.assertEqual(txn.date, datetime.date(2024, 3, 15))
        self.assertEqual(txn.payee, "Bäckerei")
        self.assertEqual(txn.narration, "Brot")
        self.assertEqual(txn.meta["uuid"], "DE001")
        self.assertEqual(len(txn.postings), 3)
        self.assertEqual(txn.postings[1].account, "Assets:Checking")
        self.assertEqual(txn.postings[1].units.number, D("-12.50"))
        self.assertEqual(bal.date, datetime.date(2024, 3, 16))
        self.assertEqual(bal.amount.number, D("0.00"))

    def test_identify_and_extract_fr(self):
        path = _write_csv(
            self.tmpdir.name,
            "paypal_fr.csv",
            FR_HEADERS,
            [
                {
                    "Date": "15/03/2024",
                    "Heure": "14:00:00",
                    "Fuseau horaire": "CET",
                    "Nom": "Librairie",
                    "Type": "Paiement Express Checkout",
                    "État": "Terminé",
                    "Devise": "EUR",
                    "Avant commission": "-25,50",
                    "Commission": "0,00",
                    "Net": "-25,50",
                    "De l'adresse email": "alice@example.com",
                    "À l'adresse email": "librairie@example.fr",
                    "Numéro de transaction": "FR001",
                    "Titre de l'objet": "Roman",
                    "Solde": "-25,50",
                },
                {
                    "Date": "15/03/2024",
                    "Heure": "14:00:01",
                    "Fuseau horaire": "CET",
                    "Nom": "",
                    "Type": "Virement bancaire sur le compte PayPal",
                    "État": "Terminé",
                    "Devise": "EUR",
                    "Avant commission": "25,50",
                    "Commission": "0,00",
                    "Net": "25,50",
                    "Numéro de transaction": "FR002",
                    "Numéro de la transaction de référence": "FR001",
                    "Solde": "0,00",
                },
            ],
        )

        importer = self._make_importer(language=lang.fr())
        self.assertTrue(importer.identify(path))
        self.assertFalse(self._make_importer(language=lang.en()).identify(path))

        entries = importer.extract(path)
        self.assertEqual(len(entries), 2)
        txn, bal = entries
        self.assertEqual(txn.date, datetime.date(2024, 3, 15))
        self.assertEqual(txn.payee, "Librairie")
        self.assertEqual(txn.narration, "Roman")
        self.assertEqual(txn.meta["uuid"], "FR001")
        self.assertEqual(len(txn.postings), 3)
        self.assertEqual(txn.postings[1].account, "Assets:Checking")
        self.assertEqual(txn.postings[1].units.number, D("-25.50"))
        self.assertEqual(bal.date, datetime.date(2024, 3, 16))
        self.assertEqual(bal.amount.number, D("0.00"))

    def test_identify_and_extract_en_us(self):
        path = _write_csv(
            self.tmpdir.name,
            "paypal_us.csv",
            EN_HEADERS,
            [
                {
                    "Date": "03/15/2024",
                    "Time": "09:30:00",
                    "TimeZone": "PST",
                    "Name": "US Store",
                    "Type": "Express Checkout Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-1,234.56",
                    "Fee": "0.00",
                    "Net": "-1,234.56",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "store@example.com",
                    "Transaction ID": "US001",
                    "Item Title": "Laptop",
                    "Balance": "500.00",
                },
                {
                    "Date": "04/05/2024",
                    "Time": "11:00:00",
                    "TimeZone": "PDT",
                    "Name": "Coffee Shop",
                    "Type": "Website Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-53.00",
                    "Fee": "0.00",
                    "Net": "-53.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "coffee@example.com",
                    "Transaction ID": "US002",
                    "Balance": "447.00",
                },
            ],
        )

        importer = self._make_importer(language=lang.en_us())
        self.assertTrue(importer.identify(path))

        entries = importer.extract(path)
        self.assertEqual(len(entries), 3)

        txn1, txn2, bal = entries
        self.assertEqual(txn1.date, datetime.date(2024, 3, 15))
        self.assertEqual(txn1.payee, "US Store")
        self.assertEqual(txn1.narration, "Laptop")
        self.assertEqual(txn1.postings[0].units.number, D("-1234.56"))
        self.assertEqual(txn1.postings[0].units.currency, "USD")

        self.assertEqual(txn2.date, datetime.date(2024, 4, 5))
        self.assertEqual(txn2.postings[0].units.number, D("-53.00"))
        self.assertEqual(txn2.postings[0].units.currency, "USD")

        self.assertIsInstance(bal, data.Balance)
        self.assertEqual(bal.date, datetime.date(2024, 4, 6))
        self.assertEqual(bal.amount.number, D("447.00"))
        self.assertEqual(bal.amount.currency, "USD")

        self.assertEqual(importer.date(path), datetime.date(2024, 4, 6))

    def test_extract_header_only_and_blank_balance(self):
        importer = self._make_importer(language=lang.en_us())

        header_only = self._write_en_csv([], filename="header_only.csv")
        self.assertEqual(importer.extract(header_only), [])

        path = _write_csv(
            self.tmpdir.name,
            "blank_balance.csv",
            EN_HEADERS,
            [
                {
                    "Date": "03/15/2024",
                    "Time": "09:00:00",
                    "TimeZone": "PST",
                    "Name": "Shop A",
                    "Type": "Express Checkout Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-10.00",
                    "Fee": "0.00",
                    "Net": "-10.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "a@example.com",
                    "Transaction ID": "B001",
                    "Balance": "90.00",
                },
                {
                    "Date": "03/16/2024",
                    "Time": "09:00:00",
                    "TimeZone": "PST",
                    "Name": "Shop B",
                    "Type": "Express Checkout Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-5.00",
                    "Fee": "0.00",
                    "Net": "-5.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "b@example.com",
                    "Transaction ID": "B002",
                    "Balance": "",
                },
            ],
        )

        entries = importer.extract(path)
        self.assertEqual(len(entries), 3)
        bal = entries[-1]
        self.assertIsInstance(bal, data.Balance)
        self.assertEqual(bal.date, datetime.date(2024, 3, 16))
        self.assertEqual(bal.amount.number, D("90.00"))

    def test_extract_skips_memo_rows_and_temporary_holds(self):
        headers = [*EN_HEADERS, "Balance Impact"]
        path = _write_csv(
            self.tmpdir.name,
            "memo_and_holds.csv",
            headers,
            [
                {
                    "Date": "04/27/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Online Store",
                    "Type": "General Authorization",
                    "Status": "Pending",
                    "Currency": "USD",
                    "Gross": "-100.00",
                    "Fee": "0.00",
                    "Net": "-100.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "store@example.com",
                    "Transaction ID": "AUTH1",
                    "Balance": "25.00",
                    "Balance Impact": "Memo",
                },
                {
                    "Date": "04/27/2024",
                    "Time": "10:00:01",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "Account Hold for Open Authorization",
                    "Status": "Pending",
                    "Currency": "USD",
                    "Gross": "-25.00",
                    "Fee": "0.00",
                    "Net": "-25.00",
                    "Transaction ID": "HOLD1",
                    "Reference Txn ID": "AUTH2",
                    "Balance": "0.00",
                    "Balance Impact": "Debit",
                },
                {
                    "Date": "04/27/2024",
                    "Time": "10:01:00",
                    "TimeZone": "PDT",
                    "Name": "Online Store",
                    "Type": "Express Checkout Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-99.00",
                    "Fee": "0.00",
                    "Net": "-99.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "store@example.com",
                    "Transaction ID": "PAY1",
                    "Reference Txn ID": "AUTH2",
                    "Item Title": "Headphones",
                    "Balance": "-99.00",
                    "Balance Impact": "Debit",
                },
                {
                    "Date": "04/27/2024",
                    "Time": "10:01:01",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "Reversal of General Account Hold",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "25.00",
                    "Fee": "0.00",
                    "Net": "25.00",
                    "Transaction ID": "REV1",
                    "Reference Txn ID": "HOLD1",
                    "Balance": "-74.00",
                    "Balance Impact": "Credit",
                },
                {
                    "Date": "04/27/2024",
                    "Time": "10:01:02",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "Bank Deposit to PP Account ",
                    "Status": "Pending",
                    "Currency": "USD",
                    "Gross": "74.00",
                    "Fee": "0.00",
                    "Net": "74.00",
                    "Transaction ID": "DEP1",
                    "Reference Txn ID": "PAY1",
                    "Balance": "0.00",
                    "Balance Impact": "Credit",
                },
                {
                    "Date": "04/28/2024",
                    "Time": "10:02:00",
                    "TimeZone": "PDT",
                    "Name": "Online Store",
                    "Type": "General Authorization",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-100.00",
                    "Fee": "0.00",
                    "Net": "-100.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "store@example.com",
                    "Transaction ID": "AUTH2",
                    "Balance": "0.00",
                    "Balance Impact": "Memo",
                },
            ],
        )

        importer = self._make_importer(language=lang.en_us())
        self.assertTrue(importer.identify(path))
        entries = importer.extract(path)

        self.assertEqual(len(entries), 2)
        txn, bal = entries
        self.assertIsInstance(txn, data.Transaction)
        self.assertEqual(txn.date, datetime.date(2024, 4, 27))
        self.assertEqual(txn.meta["uuid"], "PAY1")
        self.assertEqual(len(txn.postings), 3)
        self.assertEqual(txn.postings[0].account, "Assets:PayPal")
        self.assertEqual(txn.postings[0].units.number, D("-99.00"))
        self.assertEqual(txn.postings[1].account, "Assets:Checking")
        self.assertEqual(txn.postings[1].units.number, D("-74.00"))
        self.assertEqual(txn.postings[2].account, "Assets:PayPal")
        self.assertEqual(txn.postings[2].units.number, D("74.00"))

        self.assertIsInstance(bal, data.Balance)
        self.assertEqual(bal.date, datetime.date(2024, 4, 28))
        self.assertEqual(bal.amount.number, D("0.00"))

    def test_extract_skips_memo_rows_in_de_and_fr(self):
        de_path = _write_csv(
            self.tmpdir.name,
            "memo_de.csv",
            [*DE_HEADERS, "Auswirkung auf Guthaben"],
            [
                {
                    "Datum": "15.03.2024",
                    "Uhrzeit": "10:00:00",
                    "Zeitzone": "MEZ",
                    "Name": "Shop",
                    "Typ": "Allgemeine Autorisierung",
                    "Status": "Ausstehend",
                    "Währung": "EUR",
                    "Brutto": "-20,00",
                    "Gebühr": "0,00",
                    "Netto": "-20,00",
                    "Absender E-Mail-Adresse": "alice@example.com",
                    "Empfänger E-Mail-Adresse": "shop@example.de",
                    "Transaktionscode": "DEMEMO",
                    "Guthaben": "0,00",
                    "Auswirkung auf Guthaben": "Memo",
                },
            ],
        )
        self.assertEqual(
            self._make_importer(language=lang.de()).extract(de_path),
            [],
        )

        fr_path = _write_csv(
            self.tmpdir.name,
            "memo_fr.csv",
            [*FR_HEADERS, "Impact sur le solde"],
            [
                {
                    "Date": "15/03/2024",
                    "Heure": "10:00:00",
                    "Fuseau horaire": "CET",
                    "Nom": "Boutique",
                    "Type": "Autorisation standard",
                    "État": "En attente",
                    "Devise": "EUR",
                    "Avant commission": "-20,00",
                    "Commission": "0,00",
                    "Net": "-20,00",
                    "De l'adresse email": "alice@example.com",
                    "À l'adresse email": "boutique@example.fr",
                    "Numéro de transaction": "FRMEMO",
                    "Solde": "0,00",
                    "Impact sur le solde": "Mémo",
                },
            ],
        )
        self.assertEqual(
            self._make_importer(language=lang.fr()).extract(fr_path),
            [],
        )

    def test_extract_withdrawals_and_card_deposits(self):
        path = _write_csv(
            self.tmpdir.name,
            "transfers.csv",
            EN_HEADERS,
            [
                {
                    "Date": "05/01/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Online Shop",
                    "Type": "Express Checkout Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-40.00",
                    "Fee": "0.00",
                    "Net": "-40.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "TR01",
                    "Balance": "-40.00",
                },
                {
                    "Date": "05/01/2024",
                    "Time": "10:00:01",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "General Card Deposit",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "40.00",
                    "Fee": "0.00",
                    "Net": "40.00",
                    "Transaction ID": "TR02",
                    "Reference Txn ID": "TR01",
                    "Balance": "0.00",
                },
                {
                    "Date": "05/10/2024",
                    "Time": "12:00:00",
                    "TimeZone": "PDT",
                    "Name": "Bank Transfer",
                    "Type": "User Initiated Withdrawal",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-75.00",
                    "Fee": "0.00",
                    "Net": "-75.00",
                    "From Email Address": "alice@example.com",
                    "Transaction ID": "TR03",
                    "Balance": "25.00",
                },
                {
                    "Date": "05/12/2024",
                    "Time": "12:00:00",
                    "TimeZone": "PDT",
                    "Name": "Bank Transfer",
                    "Type": "General Withdrawal",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-25.00",
                    "Fee": "0.00",
                    "Net": "-25.00",
                    "From Email Address": "alice@example.com",
                    "Transaction ID": "TR04",
                    "Balance": "0.00",
                },
            ],
        )

        entries = self._make_importer(language=lang.en_us()).extract(path)
        self.assertEqual(len(entries), 4)
        purchase, withdrawal1, withdrawal2, bal = entries

        self.assertEqual(len(purchase.postings), 3)
        self.assertEqual(purchase.postings[1].account, "Assets:Checking")
        self.assertEqual(purchase.postings[1].units.number, D("-40.00"))
        self.assertEqual(purchase.postings[2].account, "Assets:PayPal")
        self.assertEqual(purchase.postings[2].units.number, D("40.00"))

        self.assertEqual(len(withdrawal1.postings), 2)
        self.assertEqual(withdrawal1.postings[0].account, "Assets:Checking")
        self.assertEqual(withdrawal1.postings[0].units.number, D("75.00"))
        self.assertEqual(withdrawal1.postings[1].account, "Assets:PayPal")
        self.assertEqual(withdrawal1.postings[1].units.number, D("-75.00"))

        self.assertEqual(len(withdrawal2.postings), 2)
        self.assertEqual(withdrawal2.postings[0].account, "Assets:Checking")
        self.assertEqual(withdrawal2.postings[0].units.number, D("25.00"))
        self.assertEqual(withdrawal2.postings[1].account, "Assets:PayPal")
        self.assertEqual(withdrawal2.postings[1].units.number, D("-25.00"))

        self.assertIsInstance(bal, data.Balance)
        self.assertEqual(bal.amount.number, D("0.00"))

    def test_extract_negative_and_refunded_fees(self):
        path = _write_csv(
            self.tmpdir.name,
            "fees.csv",
            EN_HEADERS,
            [
                {
                    "Date": "06/01/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Buyer",
                    "Type": "General Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "100.00",
                    "Fee": "-3.20",
                    "Net": "96.80",
                    "From Email Address": "buyer@example.com",
                    "To Email Address": "alice@example.com",
                    "Transaction ID": "FEE01",
                    "Balance": "96.80",
                },
                {
                    "Date": "06/02/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Buyer",
                    "Type": "Payment Refund",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-100.00",
                    "Fee": "2.90",
                    "Net": "-97.10",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "buyer@example.com",
                    "Transaction ID": "FEE02",
                    "Balance": "-0.30",
                },
                {
                    "Date": "06/03/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Instant Bank Transfer",
                    "Type": "User Initiated Withdrawal",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-98.25",
                    "Fee": "-1.75",
                    "Net": "-100.00",
                    "From Email Address": "alice@example.com",
                    "Transaction ID": "FEE03",
                    "Balance": "-100.30",
                },
                {
                    "Date": "06/04/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Friend",
                    "Type": "General Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "10.00",
                    "Fee": "",
                    "Net": "10.00",
                    "From Email Address": "friend@example.com",
                    "To Email Address": "alice@example.com",
                    "Transaction ID": "FEE04",
                    "Balance": "-90.30",
                },
            ],
        )

        entries = self._make_importer(language=lang.en_us()).extract(path)
        self.assertEqual(len(entries), 5)
        received, refund, withdrawal, no_fee, _bal = entries

        self.assertEqual(len(received.postings), 2)
        self.assertEqual(received.postings[0].account, "Assets:PayPal")
        self.assertEqual(received.postings[0].units.number, D("96.80"))
        self.assertEqual(received.postings[1].account, "Expenses:Fees:PayPal")
        self.assertEqual(received.postings[1].units.number, D("3.20"))

        self.assertEqual(len(refund.postings), 2)
        self.assertEqual(refund.postings[0].account, "Assets:PayPal")
        self.assertEqual(refund.postings[0].units.number, D("-97.10"))
        self.assertEqual(refund.postings[1].account, "Expenses:Fees:PayPal")
        self.assertEqual(refund.postings[1].units.number, D("-2.90"))

        self.assertEqual(len(withdrawal.postings), 3)
        self.assertEqual(withdrawal.postings[0].account, "Assets:Checking")
        self.assertEqual(withdrawal.postings[0].units.number, D("98.25"))
        self.assertEqual(withdrawal.postings[1].account, "Assets:PayPal")
        self.assertEqual(withdrawal.postings[1].units.number, D("-100.00"))
        self.assertEqual(withdrawal.postings[2].account, "Expenses:Fees:PayPal")
        self.assertEqual(withdrawal.postings[2].units.number, D("1.75"))
        self.assertEqual(sum(p.units.number for p in withdrawal.postings), D("0"))

        self.assertEqual(len(no_fee.postings), 1)
        self.assertEqual(no_fee.postings[0].units.number, D("10.00"))

    def test_extract_refund_and_withdrawal_not_merged_into_original_purchase(self):
        path = _write_csv(
            self.tmpdir.name,
            "refund_linking.csv",
            EN_HEADERS,
            [
                {
                    "Date": "09/16/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Online Shop",
                    "Type": "PreApproved Payment Bill User Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-50.00",
                    "Fee": "0.00",
                    "Net": "-50.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "ORIG1",
                    "Balance": "-50.00",
                },
                {
                    "Date": "09/16/2024",
                    "Time": "10:00:01",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "Bank Deposit to PP Account ",
                    "Status": "Pending",
                    "Currency": "USD",
                    "Gross": "50.00",
                    "Fee": "0.00",
                    "Net": "50.00",
                    "Transaction ID": "DEP1",
                    "Reference Txn ID": "ORIG1",
                    "Balance": "0.00",
                },
                {
                    "Date": "09/20/2024",
                    "Time": "14:00:00",
                    "TimeZone": "PDT",
                    "Name": "Online Shop",
                    "Type": "Payment Refund",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "50.00",
                    "Fee": "0.00",
                    "Net": "50.00",
                    "From Email Address": "shop@example.com",
                    "To Email Address": "alice@example.com",
                    "Transaction ID": "REF1",
                    "Reference Txn ID": "ORIG1",
                    "Balance": "50.00",
                },
                {
                    "Date": "09/20/2024",
                    "Time": "14:00:01",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "General Withdrawal",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-50.00",
                    "Fee": "0.00",
                    "Net": "-50.00",
                    "Transaction ID": "WD1",
                    "Reference Txn ID": "ORIG1",
                    "Balance": "0.00",
                },
            ],
        )

        entries = self._make_importer(language=lang.en_us()).extract(path)
        self.assertEqual(len(entries), 4)
        purchase, refund, withdrawal, bal = entries

        self.assertEqual(purchase.date, datetime.date(2024, 9, 16))
        self.assertEqual(len(purchase.postings), 3)

        self.assertEqual(refund.date, datetime.date(2024, 9, 20))
        self.assertEqual(refund.meta["uuid"], "REF1")
        self.assertEqual(len(refund.postings), 1)
        self.assertEqual(refund.postings[0].units.number, D("50.00"))

        self.assertEqual(withdrawal.date, datetime.date(2024, 9, 20))
        self.assertEqual(withdrawal.meta["uuid"], "WD1")
        self.assertEqual(len(withdrawal.postings), 2)
        self.assertEqual(withdrawal.postings[0].account, "Assets:Checking")
        self.assertEqual(withdrawal.postings[0].units.number, D("50.00"))
        self.assertEqual(withdrawal.postings[1].account, "Assets:PayPal")
        self.assertEqual(withdrawal.postings[1].units.number, D("-50.00"))

        self.assertIsInstance(bal, data.Balance)
        self.assertEqual(bal.date, datetime.date(2024, 9, 21))

    def test_extract_same_day_refund_and_empty_ids_not_merged(self):
        path = _write_csv(
            self.tmpdir.name,
            "same_day_and_empty_id.csv",
            EN_HEADERS,
            [
                {
                    "Date": "10/01/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Shop",
                    "Type": "Express Checkout Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-20.00",
                    "Fee": "0.00",
                    "Net": "-20.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.com",
                    "Transaction ID": "P1",
                    "Balance": "-20.00",
                },
                {
                    "Date": "10/01/2024",
                    "Time": "12:00:00",
                    "TimeZone": "PDT",
                    "Name": "Shop",
                    "Type": "Payment Refund",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "20.00",
                    "Fee": "0.00",
                    "Net": "20.00",
                    "From Email Address": "shop@example.com",
                    "To Email Address": "alice@example.com",
                    "Transaction ID": "R1",
                    "Reference Txn ID": "P1",
                    "Balance": "0.00",
                },
                {
                    "Date": "10/02/2024",
                    "Time": "09:00:00",
                    "TimeZone": "PDT",
                    "Name": "Shop A",
                    "Type": "Website Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-5.00",
                    "Fee": "0.00",
                    "Net": "-5.00",
                    "From Email Address": "alice@example.com",
                    "Transaction ID": "",
                    "Reference Txn ID": "",
                    "Balance": "-5.00",
                },
                {
                    "Date": "10/02/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Shop B",
                    "Type": "Website Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-7.00",
                    "Fee": "0.00",
                    "Net": "-7.00",
                    "From Email Address": "alice@example.com",
                    "Transaction ID": "",
                    "Reference Txn ID": "",
                    "Balance": "-12.00",
                },
            ],
        )

        entries = self._make_importer(language=lang.en_us()).extract(path)
        txns = [e for e in entries if isinstance(e, data.Transaction)]
        self.assertEqual(len(txns), 4)
        self.assertEqual(
            [t.postings[0].units.number for t in txns],
            [
                D("-20.00"),
                D("20.00"),
                D("-5.00"),
                D("-7.00"),
            ],
        )

    def test_extract_standalone_currency_conversion(self):
        path = _write_csv(
            self.tmpdir.name,
            "standalone_fx.csv",
            EN_HEADERS,
            [
                {
                    "Date": "11/01/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "General Currency Conversion",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-100.00",
                    "Fee": "0.00",
                    "Net": "-100.00",
                    "From Email Address": "alice@example.com",
                    "Transaction ID": "FX1",
                    "Reference Txn ID": "",
                    "Balance": "0.00",
                },
                {
                    "Date": "11/01/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "General Currency Conversion",
                    "Status": "Completed",
                    "Currency": "EUR",
                    "Gross": "90.00",
                    "Fee": "0.00",
                    "Net": "90.00",
                    "To Email Address": "alice@example.com",
                    "Transaction ID": "FX2",
                    "Reference Txn ID": "",
                    "Balance": "90.00",
                },
            ],
        )

        entries = self._make_importer(language=lang.en_us()).extract(path)
        self.assertEqual(len(entries), 2)
        txn, bal = entries
        self.assertEqual(len(txn.postings), 2)
        self.assertEqual(txn.postings[0].units.number, D("-100.00"))
        self.assertEqual(txn.postings[0].units.currency, "USD")
        self.assertEqual(txn.postings[1].units.number, D("90.00"))
        self.assertEqual(txn.postings[1].units.currency, "EUR")
        self.assertEqual(bal.amount.number, D("90.00"))
        self.assertEqual(bal.amount.currency, "EUR")

    def test_extract_with_default_expense_account(self):
        path = _write_csv(
            self.tmpdir.name,
            "balanced.csv",
            EN_HEADERS,
            [
                {
                    "Date": "07/01/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Buyer",
                    "Type": "General Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "100.00",
                    "Fee": "-3.20",
                    "Net": "96.80",
                    "From Email Address": "buyer@example.com",
                    "To Email Address": "alice@example.com",
                    "Transaction ID": "BAL1",
                    "Balance": "96.80",
                },
                {
                    "Date": "07/02/2024",
                    "Time": "11:00:00",
                    "TimeZone": "PDT",
                    "Name": "Foreign Shop",
                    "Type": "Website Payment",
                    "Status": "Completed",
                    "Currency": "EUR",
                    "Gross": "-10.00",
                    "Fee": "0.00",
                    "Net": "-10.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "shop@example.eu",
                    "Transaction ID": "BAL2",
                    "Balance": "-10.00",
                },
                {
                    "Date": "07/02/2024",
                    "Time": "11:00:01",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "Bank Deposit to PP Account ",
                    "Status": "Pending",
                    "Currency": "USD",
                    "Gross": "11.00",
                    "Fee": "0.00",
                    "Net": "11.00",
                    "Transaction ID": "BAL3",
                    "Reference Txn ID": "BAL2",
                    "Balance": "107.80",
                },
                {
                    "Date": "07/02/2024",
                    "Time": "11:00:02",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "General Currency Conversion",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-11.00",
                    "Fee": "0.00",
                    "Net": "-11.00",
                    "Transaction ID": "BAL4",
                    "Reference Txn ID": "BAL2",
                    "Balance": "96.80",
                },
                {
                    "Date": "07/02/2024",
                    "Time": "11:00:03",
                    "TimeZone": "PDT",
                    "Name": "",
                    "Type": "General Currency Conversion",
                    "Status": "Completed",
                    "Currency": "EUR",
                    "Gross": "10.00",
                    "Fee": "0.00",
                    "Net": "10.00",
                    "Transaction ID": "BAL5",
                    "Reference Txn ID": "BAL2",
                    "Balance": "0.00",
                },
                {
                    "Date": "07/05/2024",
                    "Time": "12:00:00",
                    "TimeZone": "PDT",
                    "Name": "Bank Transfer",
                    "Type": "User Initiated Withdrawal",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-96.80",
                    "Fee": "0.00",
                    "Net": "-96.80",
                    "From Email Address": "alice@example.com",
                    "Transaction ID": "BAL6",
                    "Balance": "0.00",
                },
            ],
        )

        importer = self._make_importer(
            language=lang.en_us(),
            default_expense_account="Expenses:Uncategorized",
        )
        entries = importer.extract(path)
        self.assertEqual(len(entries), 4)

        received, fx_purchase, withdrawal, bal = entries
        self.assertEqual(len(received.postings), 3)
        self.assertEqual(received.postings[2].account, "Expenses:Uncategorized")
        self.assertEqual(received.postings[2].units.number, D("-100.00"))

        self.assertEqual(len(fx_purchase.postings), 6)
        self.assertEqual(fx_purchase.postings[1].account, "Expenses:Uncategorized")
        self.assertEqual(fx_purchase.postings[1].units.number, D("10.00"))
        self.assertEqual(fx_purchase.postings[1].units.currency, "EUR")

        # Pure checking transfer must not get a spurious default_expense_account posting
        self.assertEqual(len(withdrawal.postings), 2)
        self.assertIsInstance(bal, data.Balance)

        ledger_text = (
            "2024-01-01 open Assets:PayPal\n"
            "2024-01-01 open Assets:Checking\n"
            "2024-01-01 open Expenses:Fees:PayPal\n"
            "2024-01-01 open Expenses:Uncategorized\n"
            + "\n".join(printer.format_entry(e) for e in entries)
        )
        _, errors, _ = loader.load_string(ledger_text)
        self.assertEqual(errors, [])

    def test_deduplicate_by_uuid_balance_and_heuristic_fallback(self):
        path = _write_csv(
            self.tmpdir.name,
            "dedupe.csv",
            EN_HEADERS,
            [
                {
                    "Date": "08/01/2024",
                    "Time": "10:00:00",
                    "TimeZone": "PDT",
                    "Name": "Coffee Shop",
                    "Type": "Express Checkout Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-5.00",
                    "Fee": "0.00",
                    "Net": "-5.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "coffee@example.com",
                    "Transaction ID": "DUP1",
                    "Balance": "95.00",
                },
                {
                    "Date": "08/01/2024",
                    "Time": "10:05:00",
                    "TimeZone": "PDT",
                    "Name": "Coffee Shop",
                    "Type": "Express Checkout Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-5.00",
                    "Fee": "0.00",
                    "Net": "-5.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "coffee@example.com",
                    "Transaction ID": "DUP2",
                    "Balance": "90.00",
                },
                {
                    "Date": "08/02/2024",
                    "Time": "11:00:00",
                    "TimeZone": "PDT",
                    "Name": "Book Store",
                    "Type": "Website Payment",
                    "Status": "Completed",
                    "Currency": "USD",
                    "Gross": "-20.00",
                    "Fee": "0.00",
                    "Net": "-20.00",
                    "From Email Address": "alice@example.com",
                    "To Email Address": "books@example.com",
                    "Transaction ID": "DUP3",
                    "Balance": "70.00",
                },
            ],
        )

        importer = self._make_importer(
            language=lang.en_us(),
            default_expense_account="Expenses:Uncategorized",
        )
        entries = importer.extract(path)

        # Existing ledger contains:
        # 1. DUP1 (recategorized to Expenses:Food:Coffee) -> match by uuid
        # 2. Manual entry without uuid matching DUP3 -> match via fallback
        # 3. The same Balance directive -> match as duplicate
        existing = [
            data.Transaction(
                meta={"filename": "ledger.beancount", "lineno": 1, "uuid": "DUP1"},
                date=datetime.date(2024, 8, 1),
                flag=flags.FLAG_OKAY,
                payee="Edited Payee",
                narration="Recategorized coffee",
                tags=set(),
                links=set(),
                postings=[
                    data.Posting(
                        "Assets:PayPal",
                        amount.Amount(D("-5.00"), "USD"),
                        None,
                        None,
                        None,
                        None,
                    ),
                    data.Posting(
                        "Expenses:Food:Coffee",
                        amount.Amount(D("5.00"), "USD"),
                        None,
                        None,
                        None,
                        None,
                    ),
                ],
            ),
            data.Transaction(
                meta={"filename": "ledger.beancount", "lineno": 10},
                date=datetime.date(2024, 8, 2),
                flag=flags.FLAG_OKAY,
                payee="Book Store",
                narration="Manual book entry",
                tags=set(),
                links=set(),
                postings=[
                    data.Posting(
                        "Assets:PayPal",
                        amount.Amount(D("-20.00"), "USD"),
                        None,
                        None,
                        None,
                        None,
                    ),
                    data.Posting(
                        "Expenses:Uncategorized",
                        amount.Amount(D("20.00"), "USD"),
                        None,
                        None,
                        None,
                        None,
                    ),
                ],
            ),
            data.Balance(
                meta={"filename": "ledger.beancount", "lineno": 20},
                date=datetime.date(2024, 8, 3),
                account="Assets:PayPal",
                amount=amount.Amount(D("70.00"), "USD"),
                tolerance=None,
                diff_amount=None,
            ),
        ]

        importer.deduplicate(entries, existing)
        txn1, txn2, txn3, bal = entries

        # DUP1 matched by uuid despite edited payee and different expense account
        self.assertIn(bg_extract.DUPLICATE, txn1.meta)
        # DUP2 has same date & amount as DUP1 but distinct uuid -> NOT a duplicate
        self.assertNotIn(bg_extract.DUPLICATE, txn2.meta)
        # DUP3 matched existing manual entry (no uuid) via heuristic fallback
        self.assertIn(bg_extract.DUPLICATE, txn3.meta)
        # Identical Balance directive marked as duplicate
        self.assertIn(bg_extract.DUPLICATE, bal.meta)


if __name__ == "__main__":
    unittest.main()
