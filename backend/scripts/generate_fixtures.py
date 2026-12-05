import csv
from pathlib import Path

import fitz
from openpyxl import Workbook


def main():
    target = Path("tests/fixtures")
    target.mkdir(parents=True, exist_ok=True)
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "SYNTHETIC TEST FIXTURE — NOT CUSTOMER DATA", fontsize=10)
    page.insert_text((72, 110), "Part Number: ENC-100\nRevision: A\nQuantity: 25\nMaterial: SS304\nThickness: 1.5 mm\nFinish: Powder coat black\nDelivery: 2026-09-30\nCertificate: Material certificate required\nInspection: FAI required", fontsize=12)
    pdf.save(target / "rfq-synthetic.pdf")
    pdf.close()
    with (target / "quotes-synthetic.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["quote_reference", "part_number", "description", "material", "process", "quantity", "recorded_price", "currency"])
        writer.writeheader()
        writer.writerow({
            "quote_reference": "SYNTHETIC-Q-001", "part_number": "ENC-100",
            "description": "Sheet metal enclosure", "material": "SS304",
            "process": "sheet_metal", "quantity": "25", "recorded_price": "125.00", "currency": "USD",
        })
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Part Number", "Revision", "Quantity", "Material"])
    sheet.append(["ENC-100", "A", 25, "SS304"])
    workbook.save(target / "parts-synthetic.xlsx")
    print(f"Generated labelled synthetic fixtures under {target}")


if __name__ == "__main__":
    main()
