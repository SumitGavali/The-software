RFQ INTELLIGENCE DESK — REALISTIC SYNTHETIC TEST PACK
All organisations, people, addresses, email domains, part numbers, drawings and commercial records in this pack are fictional.
The drawing is schematic and explicitly NOT FOR MANUFACTURE. Do not use it for production.

Suggested RFQ:
Customer: Northstar Industrial Systems Pvt. Ltd. (fictional)
Customer RFQ reference: NSI-26-1187
Process: Sheet metal fabrication
Primary part: BRK-204

FILES
01_Customer_RFQ_Email.pdf
02_Customer_Part_Schedule.xlsx
03_Technical_Specification_Rev02.pdf
04_Drawing_NSI-BRK-204_RevA.pdf
05_Drawing_NSI-BRK-204_RevB.pdf
06_Engineering_Clarification_Email.eml
07_Historical_Quote_History.xlsx

INTENTIONAL TEST CONDITIONS
1. Quantity conflict: customer email says 500; part schedule and clarification email refer to 5,000.
2. Material wording: email says stainless steel grade 304; spreadsheet says AISI 304; spec says SS304.
   Do not assume aliases unless configured in the application.
3. Revision: Rev B supersedes Rev A. The drawing changes slot position and tightens slot-position tolerance.
4. Special requirements: EN 10204 3.1 material certificate, FAI, +/-0.05 mm locating-slot tolerance,
   powder coat RAL 7035, coating thickness/adhesion evidence, masking of bonding face, individual protection.
5. Missing/uncertain information: exact delivery date, coating thickness acceptance range, confirmation of
   quantity, and whether partial shipment is allowed.
6. Historical quote recall: exact BRK-204 record, near-match BRK-204-R1, similar BRK-205 and unrelated records.

EXPECTED BEHAVIOUR
- F1: extract candidate fields with evidence; never auto-confirm.
- F2: surface genuinely missing or uncertain requirements; don't flag fields that are explicitly specified.
- F3: flag quantity contradiction; preserve source values. Material terms should only be treated as equivalent
  if an organisation-approved alias exists.
- F4: compare Rev A and Rev B; identify changed revision, moved slot and tightened tolerance. Since drawings
  are schematic, do not interpret geometry or infer manufacturability.
- F5: source-link certificate, FAI, tolerance, coating, masking, packing and delivery flags.
- F6: rank exact and similar historical records with reasons. Display historical prices only as references.
- Workflow: critical unresolved quantity conflict must block Ready if configured as blocking.
- Export: output must reflect persisted reviewer decisions and retain unresolved warnings.

IMPORTANT
This is a functional QA fixture, not an engineering drawing or a real customer RFQ. Do not use its dimensions
or prices for manufacturing or commercial decisions.
