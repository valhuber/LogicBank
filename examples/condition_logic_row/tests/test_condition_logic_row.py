"""
Condition lambdas with logic_row (1.34.13): as_condition, if_condition and when_condition take (row) or (row, logic_row).
when_condition(row, logic_row) is evaluated once and fires when True: the lambda states the edge ("from review to
submitted"), which the one-argument form cannot (it only sees "is submitted now").
"""

import logging, sys, os

import sqlalchemy

from logic_bank_utils import util as logic_bank_utils

(did_fix_path, sys_env_info) = \
    logic_bank_utils.add_python_path(project_dir="LogicBank", my_file=__file__)

from logic_bank.logic_bank import LogicBank
from logic_bank.util import ConstraintException

import examples.condition_logic_row.db.models as models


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
session_maker = sqlalchemy.orm.sessionmaker()
session_maker.configure(bind=engine)
session = session_maker()

from examples.condition_logic_row.logic import rules_bank
LogicBank.activate(session=session, activator=rules_bank.declare_logic)


def rejected(change, expected_msg: str) -> bool:
    try:
        change()
        session.commit()
    except ConstraintException as ce:
        session.rollback()
        assert expected_msg in str(ce), f"wrong message: {ce}"
        return True
    return False


def get(order_id):
    session.expire_all()
    return session.get(models.Order, order_id)   # loaded, so a change has an old value (as an API update does)


print("\nTest 1 - as_condition(row, logic_row) with is_inserted(): a new order must be started")
assert rejected(lambda: session.add(models.Order(status='submitted')), "must be started"), "new submitted order was accepted"
order = models.Order(status='started', notes="first")
session.add(order)
session.commit()
order_id = order.id

print("\nTest 2 - is_inserted() is False on update: moving to review is accepted")
get(order_id).status = 'review'
session.commit()

print("\nTest 3 - as_condition(row, logic_row) with are_attributes_changed(): notes are locked once not started")
def change_notes():
    get(order_id).notes = "changed in review"
assert rejected(change_notes, "notes cannot be changed"), "notes change in review was accepted"

print("\nTest 4 - when_condition(row, logic_row): review -> submitted needs an approver")
def submit():
    get(order_id).status = 'submitted'
assert rejected(submit, "needs an approver"), "submit from review without approver was accepted"

print("\nTest 5 - with an approver, review -> submitted is accepted; not a direct submit")
order = get(order_id)
order.approved_by = 'u2'
order.status = 'submitted'
session.commit()
assert get(order_id).direct_submit == 'N', "direct_submit set on review -> submitted"

print("\nTest 6 - started -> submitted (not from review): no approver needed, and the event marks it direct")
order2 = models.Order(status='started')
session.add(order2)
session.commit()
order2_id = order2.id
get(order2_id).status = 'submitted'
session.commit()
assert get(order2_id).direct_submit == 'Y', "when_condition(row, logic_row) event did not fire on started -> submitted"

print("\nTest 7 - if_condition(row, logic_row): published on each notes change, not on other changes")
order3 = models.Order(status='started', notes="a")
session.add(order3)
session.commit()
order3_id = order3.id
published = len(rules_bank.notes_published)
get(order3_id).notes = "b"
session.commit()
assert len(rules_bank.notes_published) == published + 1, "notes change was not published"
get(order3_id).approved_by = "x"
session.commit()
assert len(rules_bank.notes_published) == published + 1, "a change without notes was published"

print("\ntest_condition_logic_row: all tests passed\n")
