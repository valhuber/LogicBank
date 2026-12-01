"""
Transition constraints (1.34.09): Rule.constraint(when_condition=...) is checked only on the change that makes
when_condition True - it was False, or the row is new - not on later changes while it stays True.
"""

import logging, sys, os

import sqlalchemy
from sqlalchemy import text

from logic_bank_utils import util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import LogicBank
from logic_bank.util import ConstraintException

import examples.transition_constraint.db.models as models


def setup_logging():
    logic_logger = logging.getLogger('logic_logger')
    logic_logger.setLevel(logging.DEBUG)
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter('%(message)s - %(asctime)s - %(name)s - %(levelname)s'))
    logic_logger.addHandler(handler)


setup_logging()
basedir = os.path.dirname(os.path.abspath(os.path.dirname(__file__)))
db_file = os.path.join(basedir, "db/database.db")
if os.path.exists(db_file):
    os.remove(db_file)
engine = sqlalchemy.create_engine("sqlite:///" + db_file, echo=False)
models.metadata.create_all(engine)
with engine.begin() as conn:  # legacy data, written without the rules: completed, no payment method
    conn.execute(text("INSERT INTO Invoice (id, docstatus, payment_method, line_count) VALUES (1, 'CO', NULL, 1)"))
session_maker = sqlalchemy.orm.sessionmaker()
session_maker.configure(bind=engine)
session = session_maker()

from examples.transition_constraint.logic.rules_bank import declare_logic
LogicBank.activate(session=session, activator=declare_logic)


def rejected(change, expected_msg: str) -> bool:
    try:
        change()
        session.commit()
    except ConstraintException as ce:
        session.rollback()
        assert expected_msg in str(ce), f"wrong message: {ce}"
        return True
    return False


print("\nTest 1 - a draft without a payment method is accepted (the check applies on completion only)")
draft = models.Invoice(docstatus='DR', line_count=1)
session.add(draft)
session.commit()
draft_id = draft.id

print("\nTest 2 - completing it without a payment method is rejected")
def complete():
    session.get(models.Invoice, draft_id).docstatus = 'CO'
assert rejected(complete, "payment method is mandatory"), "completion without payment method was accepted"

print("\nTest 3 - with a payment method, completion is accepted")
invoice = session.get(models.Invoice, draft_id)
invoice.payment_method = 'CARD'
invoice.docstatus = 'CO'
session.commit()

assert session.get(models.Invoice, draft_id).processed == 'Y', "early_row_event when_condition did not lock on completion"

print("\nTest 4 - a later change of the completed invoice is not re-checked (when_condition stays True)")
invoice = session.get(models.Invoice, draft_id)
invoice.line_count = 0          # would fail has_lines_check, but this change is not a completion
invoice.notes = "changed after completion"
session.commit()

print("\nTest 5 - legacy completed invoice with no payment method: an unrelated change is accepted")
legacy = session.get(models.Invoice, 1)
legacy.notes = "edited"
session.commit()

print("\nTest 6 - a new row inserted completed is a transition: checked")
def insert_completed():
    session.add(models.Invoice(docstatus='CO', line_count=0, payment_method='CARD'))
assert rejected(insert_completed, "need lines"), "insert as completed without lines was accepted"

print("\nTest 7 - reactivate and complete again: checked again")
invoice = session.get(models.Invoice, draft_id)
invoice.docstatus = 'DR'
session.commit()
def complete_again():
    session.get(models.Invoice, draft_id).docstatus = 'CO'   # line_count is 0 since Test 4
assert rejected(complete_again, "need lines"), "second completion was not checked"


print("\nTest 8 - a parent change does not re-check completed children: deactivating a customer is accepted")
customer = models.Customer(isactive='Y')
session.add(customer)
session.commit()
done = models.Invoice(docstatus='DR', line_count=1, payment_method='CARD', customer_id=customer.id)
session.add(done)
session.commit()
done = session.get(models.Invoice, done.id)   # loaded, so the change has an old value (as an API update does)
done.docstatus = 'CO'
session.commit()
done_id = done.id
customer = session.get(models.Customer, customer.id)
customer.isactive = 'N'
session.commit()

print("\nTest 9 - completing a draft of the inactive customer is rejected (parent value read in the condition)")
draft2 = models.Invoice(docstatus='DR', line_count=1, payment_method='CARD', customer_id=customer.id)
session.add(draft2)
session.commit()
draft2_id = draft2.id
def complete_inactive():
    session.get(models.Invoice, draft2_id).docstatus = 'CO'
assert rejected(complete_inactive, "is inactive"), "completion for an inactive customer was accepted"

print("\nTest 10 - events with when_condition: not called while it stays True (unlock a completed invoice by hand)")
invoice = session.get(models.Invoice, done_id)   # completed in Test 8
assert invoice.processed == 'Y', "completed invoice was not locked"
invoice.processed = 'N'
invoice.notes = "unlocked by hand"
session.commit()
assert session.get(models.Invoice, done_id).processed == 'N', "event fired again on a change that was not a completion"

draft = models.Invoice(docstatus='DR', line_count=1, payment_method='CARD')
session.add(draft)
session.commit()
assert draft.processed == 'N', "event fired on a draft"

print("\ntest_transition_constraint: all tests passed\n")
