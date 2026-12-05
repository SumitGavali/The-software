import os

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Customer, Membership, Organisation, RFQ, User
from app.security import hash_password
from app.services.defaults import install_defaults


def main():
    email = os.getenv("DEMO_ADMIN_EMAIL", "").strip().lower()
    password = os.getenv("DEMO_ADMIN_PASSWORD", "")
    if not email or not password:
        raise SystemExit("Set DEMO_ADMIN_EMAIL and DEMO_ADMIN_PASSWORD before seeding demo data.")
    db = SessionLocal()
    try:
        organisation = db.scalar(select(Organisation).where(Organisation.name == "DEMO DATA — RFQ Desk"))
        if not organisation:
            organisation = Organisation(name="DEMO DATA — RFQ Desk")
            db.add(organisation)
            db.flush()
        user = db.scalar(select(User).where(User.email == email))
        if not user:
            user = User(email=email, full_name="Demo Administrator", password_hash=hash_password(password))
            db.add(user)
            db.flush()
        if not db.scalar(select(Membership.id).where(
            Membership.organisation_id == organisation.id, Membership.user_id == user.id
        )):
            db.add(Membership(organisation_id=organisation.id, user_id=user.id, role="org_admin"))
        customer = db.scalar(select(Customer).where(
            Customer.organisation_id == organisation.id, Customer.name == "Example Fabrication Customer"
        ))
        if not customer:
            customer = Customer(
                organisation_id=organisation.id,
                name="Example Fabrication Customer",
                code="DEMO-CUST",
                notes="DEMO DATA only. Replace with organisation-owned customer records.",
            )
            db.add(customer)
            db.flush()
        if not db.scalar(select(RFQ.id).where(
            RFQ.organisation_id == organisation.id,
            RFQ.customer_rfq_reference == "DEMO-RFQ-001",
        )):
            db.add(RFQ(
                organisation_id=organisation.id,
                customer_id=customer.id,
                customer_rfq_reference="DEMO-RFQ-001",
                received_date="2026-01-15",
                due_date="2026-02-15",
                process="sheet_metal",
                priority="normal",
                owner_id=user.id,
                lifecycle_status="draft",
                processing_status="idle",
                notes="DEMO DATA — synthetic RFQ; no customer files or fabricated review findings.",
            ))
        install_defaults(db, organisation.id)
        db.commit()
        print(f"Seeded labelled demo organisation {organisation.id} and administrator {email}.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
